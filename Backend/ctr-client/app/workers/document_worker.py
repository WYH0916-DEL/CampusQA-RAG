"""G2-C 文档处理 Worker：消费待处理/租约过期任务，不在 HTTP GET 内同步解析。"""

from __future__ import annotations

import asyncio
import logging

from app.core.config import get_settings
from app.modules.documents.service import process_next_pending_document

logger = logging.getLogger(__name__)


async def document_worker_loop(interval_seconds: float | None = None) -> None:
    """常驻消费循环；单次失败记录日志并稍后重试，不终止服务进程。"""

    interval = interval_seconds or max(0.2, float(get_settings().index_worker_poll_seconds))
    while True:
        try:
            worked = await process_next_pending_document()
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - Worker 临时数据库故障需下轮重试
            logger.exception("document worker iteration failed")
            worked = False
        if not worked:
            await asyncio.sleep(interval)


def main() -> None:
    """独立进程入口：`python -m app.workers.document_worker`。"""

    logging.basicConfig(level=logging.INFO)
    asyncio.run(document_worker_loop())


if __name__ == "__main__":
    main()
