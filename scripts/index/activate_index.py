#手动发布入口：负责把已经构建的，验证过的候选索引版本设为活动版本，发布IVF候选时不用重新上传pdf
from pathlib import Path
import argparse
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT))
from app.service.index_version_service import activate_index_version

def main():
    #创建命令行参数解析器。description是脚本的用途说明，可以通过-h查看
    parser=argparse.ArgumentParser(description="发布一个已验证的索引版本")
    parser.add_argument("version_id",help="要发布的索引版本号")
    args=parser.parse_args()

    try:
        activate_index_version(args.version_id)
    except Exception as exc:
        raise SystemExit(
            f"索引版本发布失败：{type(exc).__name__}:{exc}"
        )from exc

    print(f"活动索引版本已切换为：{args.version_id}")
    print("请重启 FastAPI，让服务加载该版本。")


if __name__ == "__main__":
    main()
