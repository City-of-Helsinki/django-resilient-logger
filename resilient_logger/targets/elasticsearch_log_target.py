import logging
from urllib.parse import urlparse

from elasticsearch8 import ApiError, ConflictError, Elasticsearch

from resilient_logger.errors import WrappedError
from resilient_logger.sources.abstract_log_source_entry import AbstractLogSourceEntry
from resilient_logger.targets import AbstractLogTarget
from resilient_logger.utils import content_hash

# Constants
ES_STATUS_CREATED = "created"

logger = logging.getLogger(__name__)


class ElasticsearchLogTarget(AbstractLogTarget):
    """
    Log target that sends entries to Elasticsearch.

    The constructor requires connection details, including `es_username`, `es_password`,
    and `es_index`.

    You can specify the connection using either a full `es_url` or separate fields:
    `es_host`, `es_port`, and `es_scheme`.

    If `es_url` is provided but lacks a scheme or port, the values from `es_scheme` and
    `es_port` will be used.

    If `es_compress` is enabled, HTTP compression flag will be passed to Elastic client.

    Defaults:
    - `es_scheme`: https
    - `es_port`: 9200
    - `es_compress`: False
    """

    def __init__(
        self,
        *,
        es_username: str,
        es_password: str,
        es_index: str,
        es_url: str | None = None,
        es_host: str | None = None,
        es_port: int | None = 9200,
        es_scheme: str | None = "https",
        es_compress: bool = False,
        required: bool = True,
    ) -> None:
        if not es_url:
            scheme = es_scheme
            host = es_host
            port = es_port
        else:
            if "://" not in es_url:
                es_url = f"{es_scheme}://{es_url}"

            parsed = urlparse(es_url)
            scheme: str | None = parsed.scheme
            host: str | None = parsed.hostname
            port: int | None = parsed.port or es_port

        self._index = es_index
        self._client = Elasticsearch(
            [{"host": host, "port": port, "scheme": scheme}],
            basic_auth=(es_username, es_password),
            http_compress=es_compress,
        )
        self._required = required

    def is_required(self) -> bool:
        return self._required

    def submit(self, entry: AbstractLogSourceEntry) -> tuple[bool, Exception | None]:
        document = entry.get_document()
        doc_id = content_hash(document)

        try:
            response = self._client.index(
                index=self._index,
                id=doc_id,
                document=document,
                op_type="create",
            )

            logger.info(f"Sending status: {response}")
            result = response["result"]

            if result == ES_STATUS_CREATED:
                return (True, None)

        except ConflictError:
            """
            The document key used to store log entry is the hash of the contents.
            If we receive conflict error, it means that the given entry is already
            sent to the Elasticsearch.
            """
            logger.warning(
                f"""Skipping the document with key {doc_id}, it's already submitted.""",
                extra=document,
            )

            return (True, None)
        except ApiError as e:
            if e.status_code == 413:
                """
                Payload size is too big, there is not much we can do.
                Log the details for developer to find the row and handle
                it manually.
                """
                msg = f"Payload is too big for {doc_id}. Source PK: {entry.get_id()}"
                exception = WrappedError(msg, e)
                logger.warning(msg, exc_info=e, stack_info=False)
                return (False, exception)

            return self._handle_exception(doc_id, entry, e)
        except Exception as e:
            return self._handle_exception(doc_id, entry, e)

        return (False, None)

    def _handle_exception(
        self, doc_id: str, entry: AbstractLogSourceEntry, orig_ex: Exception
    ) -> tuple[bool, Exception]:
        """
        Unknown exception, log it and keep going to avoid transaction rollbacks.
        """
        msg = f"Entry with key {doc_id} failed. Source PK: {entry.get_id()}"
        logger.warning(msg, exc_info=orig_ex, stack_info=False)
        ex = WrappedError(msg, orig_ex)
        return (False, ex)
