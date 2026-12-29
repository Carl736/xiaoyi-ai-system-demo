import logging
from app.core.request_context import request_id_context


class RequestIdFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = request_id_context.get()
        return True

def configure_logging():
    logging.basicConfig(
        level=logging.INFO,#info及以上会显示，即debug细节不会反映
        format=(
            "%(asctime)s %(levelname)s %(name)s "
            "request_id=%(request_id)s %(message)s"
        )
        #format：用格式字符串，包含时间、等级、模块名、日志内容。对应占位符是 %(asctime)s、`%(levelname)s`、`%(name)s`、`%(message)s`。
    )
    for handler in logging.getLogger().handlers:
        if not any(
            isinstance(existing_filter, RequestIdFilter)
            for existing_filter in handler.filters
        ):
            handler.addFilter(RequestIdFilter())
