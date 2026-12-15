from pathlib import Path
import sys
PROJECT_ROOT = Path(__file__).resolve().parents[2]#D:\TYPxd\xiaoyi-ai-system-demo
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
from app.service.index_version_service import rollback_active_index

#只有直接运行这个文件，下面的代码才执行
#调用回滚函数，成功时切换到上一版并赋给version id
#如果没有上一版或校验，加载失败函数会抛异常
if __name__=="__main__":
    version_id=rollback_active_index()
    print(f"已切回索引版本:{version_id}")
    print("请重启FastAPI服务，让线上进程加载该版本")
