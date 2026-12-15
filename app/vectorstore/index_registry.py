import hashlib
import json
import os
import pickle
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import faiss

PROJECT_ROOT = Path(__file__).resolve().parents[2]
VECTOR_ROOT = PROJECT_ROOT / "data" / "vectors"
VERSIONS_ROOT = VECTOR_ROOT / "versions"
ACTIVE_POINTER_PATH = VECTOR_ROOT / "active_index.json"


#安全的把一份JSON文件写到目标文件里，避免程序写到一半中断，留下半截JSON。
def atomic_write_json(path: Path, data: dict[str, Any]) -> None:
    """先写临时文件，再原子替换目标文件，避免留下半截 JSON。"""

    #创建父目录：如果目标是data/vectors/active_index.json，那么path.parent就是data/vectors
    #这行会在父目录还不存在时创建它。parents=True,允许连上级目录一起创建，；exist_ok=True表示目录已经存在也不报错
    path.parent.mkdir(parents=True, exist_ok=True)

    #创建临时文件
    file_descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.",#规定临时文件名开头是什么
        suffix=".tmp",#规定文件以.tmp结尾
        dir=path.parent,#把临时文件放在目标文件旁边
    )
    #不直接写目标文件？如果程序直接打开写内容，写到一半突然崩溃，别人可能读到被截断的文件。临时文件让新内容现在旁边写完整

    #把临时文件名转成Path
    temporary_path = Path(temporary_name)


    try:

        #把刚才mkstemp返回的文件描述符包装成常见的Py文件对象
        with os.fdopen(file_descriptor, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(data, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())

        # 临时文件和目标文件在同一目录，os.replace 可避免读到写了一半的指针。
        os.replace(temporary_path, path)


    except Exception:
        temporary_path.unlink(missing_ok=True)
        raise

#负责读取活动版本指针
#活动版本指针：一个很小的文件，告诉程序当前应该使用哪一版索引
def read_active_pointer()->dict[str,Any] | None:
    """读取活动版本指针：首次迁移时文件不存在返回None"""

    #ACTIVE_POINTER_PATH是活动指针文件的路径，‘is_file()’检查这个路径上是否存在一个文件
    #如果文件不存在函数返回None。这通常用于首次迁移：旧系统可能还没有活动指针文件，调用方可以根据None决定走旧索引配置
    if not ACTIVE_POINTER_PATH.is_file():
        return None

    #‘r’读取模式打开文件  按utf-8解码文件内容 把文件中的JSON文本解析成Py对象，结果放进pointer
    with ACTIVE_POINTER_PATH.open("r",encoding="utf-8") as stream:
        pointer = json.load(stream)

    if not isinstance(pointer,dict):
        raise ValueError("活动索引指针必须是JSON对象")

    #schema_version是指针文件格式的版本号，不是IVF索引的版本号
    #以后改成另一种结构，可以把格式版本升级为2，旧程序遇到不认识的格式时就会拒绝继续处理，而不是错误地猜文件结构
    if pointer.get("schema_version") != 1:
        raise ValueError("不支持的活动索引指针版本")

    #从pointer中取出活动索引版本
    active_version=pointer.get("active_version")


    if not isinstance(active_version,str) or not active_version:
        raise ValueError("活动索引缺少有效的active_version")

    return pointer

#负责写入活动索引指针，上一段是读指针，这一段是写指针
#他会把“新版本成为当前版本”这件事记录到active_index.json里
def write_active_pointer(
        active_version:str,
        previous_version:str |None,
)->None:
    """发布新版本时更新指针；具体何时调用，后续再接入发布流程"""

    #检查新版本号
    if not active_version:
        raise ValueError("active_version不能为空")

    #创建一个Py字典，准备写进JSON文件
    pointer={
        "schema_version":1,
        "active_version":active_version,
        "previous_version":previous_version,#切换前的版本，保留这个记录便于以后知道从哪里切过来的
        "activated_at":datetime.now(timezone.utc).isoformat(),#切换时间
    }

    #原子地写入指针文件
    #会先写完整的临时文件，没问题就替换正式指针，不会读到写一半的JSON
    atomic_write_json(ACTIVE_POINTER_PATH,pointer)


#给某一版已经构建好的索引写一张“版本说明书”，写之前检查说明单里的信息和索引文件路径是否合理
#这张说明书就是manifest。通常是一个JSON文件和FAISS文件放在同一个版本目录里，记录：
#这版索引叫什么，是Flat还是IVF
#FAISS和metadata在哪里
#有多少的向量和chunk
#用的embedding模型、对应哪份语料
#IVF的nlist、nprobe等参数
def write_version_manifest(
        version_id:str,
        manifest:dict[str,Any],
)->Path:
    """验证并写入索引版本的manifest：每个版本只允许写一次。"""
    #防止传入类似../../other-folder，使程序写到预期版本目录之外
    if (
        not version_id
        or version_id in{".",".."}
        or Path(version_id).name != version_id
        or "/" in version_id
        or "\\" in version_id
    ):
        raise ValueError("索引版本号无效")

    #检查manifest是不是字典
    if not isinstance(manifest,dict):
        raise ValueError("manifest必须是JSON对象")

    #检查manifest格式版本：当前代码只认格式版本1.检查的是manifest的字段格式，不是IVF索引版本号
    if manifest.get("schema_version") !=1:
        raise ValueError("不支持manifest格式版本")

    #确认说明单和目录说的是同一班：假设函数要把manifest写进versions/20261207_153000/：
    #那么manifest里面也必须写："version_id": "20261207_153000"
    if manifest.get("version_id") != version_id:
        raise ValueError("manifest里的version id 与目录版本号不一致")

    index_type=manifest.get("index_type")
    if index_type not in {"flat","ivf"}:
        raise ValueError("index_type只能是flat或ivf")

    index_base = manifest.get("index_base")#索引文件的基路径
    if not isinstance(index_base,str) or not index_base:
        raise ValueError("manifest缺少index_base")

    relative_base=Path(index_base)
    if relative_base.is_absolute() or ".." in relative_base.parts:
        raise ValueError("index_base必须是版本目录内的相对路径")

    #把版本目录和索引基路径组合起来，并转换成解析后的路径
    version_dir = VERSIONS_ROOT / version_id
    resolved_version_dir = version_dir.resolve()
    resolved_index_base = (version_dir / relative_base).resolve()

    #继续检查：索引基路径必须位于对应版本目录里，不能指向版本目录本身，也不能解析到外面
    if (
        resolved_index_base==resolved_version_dir
        or resolved_version_dir not in resolved_index_base.parents
    ):
        raise ValueError("index_base必须位于对应版本目录内")

    vector_count=(manifest.get("vector_count"))#FAISS里声称有多少个向量
    metadata_count=(manifest.get("metadata_count"))#metadata里声称有多少条记录
    chunk_count=manifest.get("chunk_count")#这版语料有多少个chunk

    for field_name,value in (
        ("vector_count",vector_count),
        ("metadata_count",metadata_count),
        ("chunk_count",chunk_count),
    ):
        if type(value) is not int or value<0:
            raise ValueError(f"{field_name}必须是非负整数")

    if vector_count != metadata_count or vector_count !=chunk_count:
        raise ValueError("向量数，metadata数和chunk数必须一致")

    #要求语料指纹（用来识别本次构建使用的语料版本或内容）、生成向量的embedding模型名称、创建时间都在
    for field_name in ("corpus_fingerprint","embedding_model","built_at"):
        value=manifest.get(field_name)
        if not isinstance(value,str)  or not value:
            raise ValueError(f"manifest缺少有效的{field_name}")

    #ivf版本还要记录ivf参数
    if index_type =="ivf":
        for field_name in ("nlist","nprobe"):
            value=manifest.get(field_name)
            if type(value) is not int or value<=0:
                raise ValueError(f"IVF索引的{field_name}必须是正整数")
        if manifest["nprobe"] > manifest["nlist"]:
            raise ValueError("IVF索引的nprobe不能大于nlist")

    #两个文件只要缺一个就不能写manifest
    faiss_path=Path(str(resolved_index_base)+".faiss")
    metadata_path=Path(str(resolved_index_base)+".pkl")
    if not faiss_path.is_file():
        raise FileNotFoundError(f"FAISS文件不存在：{faiss_path}")

    if not metadata_path.is_file():
        raise FileNotFoundError(f"metadata文件不存在：{metadata_path}")


    manifest_path=version_dir / "manifest.json"
    if manifest_path.exists():
        raise FileExistsError(f"版本manifest已存在，不能覆盖：{manifest_path}")

    atomic_write_json(manifest_path,manifest)
    return manifest_path


#索引保存到磁盘后，再从磁盘读回来，确认“磁盘里的FAISS、metadata和manifest确实是同一版”
def validate_version_artifacts(version_id:str)->dict[str,Any]:
    """从磁盘重新加载索引版本，并核对文件、metadata和manifest"""
    #拦截空版本号
    if (
        not isinstance(version_id,str)
        or not version_id
        or version_id in{".",".."}
        or Path(version_id).name!=version_id
        or "/" in version_id
        or "\\" in version_id
    ):
        raise ValueError("索引版本号无效")

    #把路径转成实际的绝对路径，再确认版本目录确实位于versions文件夹下面。这样做是第二道边界检查
    versions_root=VERSIONS_ROOT.resolve()
    version_dir=(VERSIONS_ROOT / version_id).resolve()

    if version_dir == versions_root or versions_root not in version_dir.parents:
        raise ValueError("版本目录必须位于version目录内")

    #读取manifest
    manifest_path=version_dir / "manifest.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"版本manifest不存在：{manifest_path}")
    with manifest_path.open("r",encoding="utf-8") as stream:
        manifest=json.load(stream)

    #检查manifest基本内容：
    if not isinstance(manifest,dict):
        raise ValueError("manifest必须是JSON对象")

    if manifest.get("schema_version") != 1:
        raise ValueError("不支持manifest 格式版本")

    if manifest.get("version_id") != version_id:
        raise ValueError("manifest 里的version_id与目录版本号不一致")

    #检查index_base，计算出两个索引文件的路径
    index_base=manifest.get("index_base")
    if not isinstance(index_base,str) or not index_base:
        raise ValueError("manifest缺少index_base")

    relative_base=Path(index_base)
    if relative_base.is_absolute() or ".." in relative_base.parts:
        raise ValueError("index_base必须是版本目录内的相对路径")

    resolved_index_base = (version_dir / relative_base).resolve()
    if (
            resolved_index_base == version_dir
            or version_dir not in resolved_index_base.parents
    ):
        raise ValueError("索引文件必须位于对应版本目录内")

    #检查两个文件存在，并从磁盘中加载
    faiss_path=Path(str(resolved_index_base)+".faiss")
    metadata_path=Path(str(resolved_index_base)+".pkl")

    if not faiss_path.is_file():
        raise FileNotFoundError(f"FAISS文件不存在：{faiss_path}")
    if not metadata_path.is_file():
        raise FileNotFoundError(f"metadata文件不存在：{metadata_path}")

    index=faiss.read_index(str(faiss_path))

    with metadata_path.open("rb") as stream:
        metadata=pickle.load(stream)#把字节内容还原成Python对象

    if not index.is_trained:
        raise ValueError("FAISS索引尚未训练完成")

    if not isinstance(metadata,list):
        raise ValueError("metadata必须是列表")

    if any(not isinstance(item,dict) for item in metadata):
        raise ValueError("metadata中存在非字典记录")

    #比较向量、metadata和chunk数量
    counts={
        "vector_count":index.ntotal,#FAISS实际保存的向量数
        "metadata_count":len(metadata),#metadata实际有几条
        "chunk_count":len(metadata)
    }

    for field_name,actual_count in counts.items():
        expected_count=manifest.get(field_name)
        if type(expected_count) is not int or expected_count<0:
            raise ValueError(f"manifest 中的{field_name}必须是非负整数")
        if actual_count != expected_count:
            raise ValueError(
                f"{field_name} 不一致：manifest={expected_count}，实际={actual_count}"
            )

    #检查chunk id是否有效、唯一
    chunk_ids=[item.get("chunk_id") for item in metadata]
    if any(type(chunk_id)is not int for chunk_id in chunk_ids):
        raise ValueError("metadata中存在无效的chunk_id")

    if len(chunk_ids)!=len(set(chunk_ids)):
        #用set去重，如果set后缩短，说明里面有重复的chunkid
        raise ValueError("metadata中存在重复的chunk_id")

    #检查FAISS ID 和 metadata ID对应
    if not hasattr(index,"id_map"):
        raise ValueError("FAISS索引不包含自定义ID映射")#检查当前FAISS索引是否有id map属性

    faiss_ids =[
        int(value)
        for value in faiss.vector_to_array(index.id_map)#把FAISS内部保存的ID数组转成Py能处理的数组
    ]

    if len(faiss_ids) != len(set(faiss_ids)):
        raise ValueError("FAISS索引中存在重复ID")

    if set(chunk_ids) != set(faiss_ids):
        raise ValueError("FAISS ID与metadata的chunk ID不一致")

    #检查实际索引类型和IVF参数
    ivf_index=faiss.try_extract_index_ivf(index)#检查index里是否包含IVF索引
    actual_index_type="ivf" if ivf_index is not None else "flat"#取到了就是ivf 没取到就是flat

    if manifest.get("index_type") !=actual_index_type:
        raise ValueError(f"索引类型不一致：manifest={manifest.get('index_type')},"
                         f"实际={actual_index_type}")
    if ivf_index is not None:
        if manifest.get('nlist') != ivf_index.nlist:
            raise ValueError(
                f"nlist不一致：manifest={manifest.get('nlist')}"
                f"实际={ivf_index.nlist}"
            )
    nprobe=manifest.get("nprobe")
    if type(nprobe) is not int or not 1<=nprobe<=ivf_index.nlist:
        raise ValueError("manifest中的nprobe无效")

    #重新计算metadata指纹
    actual_fingerprint = compute_corpus_fingerprint(metadata)

    if actual_fingerprint!=manifest.get("corpus_fingerprint"):
        raise ValueError("metadata的语料指纹与manifest不一致")


    return manifest

#把一份教材chunk列表变成一个内容指纹。方便之后判断两份语料是不是一致。他不加密语料，也不能从指纹还原原文
def compute_corpus_fingerprint(corpus:list[dict[str,Any]])->str:
    payload=json.dumps(
        corpus,
        ensure_ascii=False,
        sort_keys=True,
        separators=("," , ":")
    )

    return hashlib.sha256(payload.encode("utf-8")).hexdigest()









































