"""Turn the table metadata into one human-readable text block for an AI prompt.

The block combines the same data the table routes expose separately:
`/tables/{table_name}/info/`, `/tables/{table_name}/fields/`,
`/tables/{table_name}/relations/` and
`/tables/{table_name}/field-data-mappings/`. The first write page contributes
its `PageContent.content` (via `/pages/{page_name}`) instead of its file name.
The services are the only data source, so this stays free of Cypher/SQL.
"""

import json
import re
import time
from datetime import date, datetime

from app.core import job_registry
from app.core.config import settings
from app.core.logging_config import logger
from app.core.services import page_service, table_service
from app.utils import ai_client


# Per-action caps, so a table used by hundreds of pages still yields a
# prompt-sized block. The full lists stay available on /tables/{name}/relations/.
MAX_READ_RELATIONS = 10
MAX_WRITE_RELATIONS = 10
MAX_OTHER_RELATIONS = 10

# How many times the description job may ask the LLM before giving up.
MAX_AI_ATTEMPTS = 5

# Same rule as app/db/repositories/description_repository.py: NULL, '' and the
# 'نامشخص' placeholder all mean "no description yet".
_EMPTY_DESCRIPTIONS = {"", "نامشخص"}

DESCRIPTION_SYSTEM_PROMPT = (
    "You document database tables. For every field listed under 'Fields without "
    "a description', write a short Persian (فارسی) description using only the "
    "context and page source you are given. Answer with a single JSON object and "
    'no other text: {"descriptions": [{"FieldName": "<exact field name>", '
    '"Description": "<short Persian description>", "confident": true}], '
    '"requested_page": null}. Set "confident" to false for every field you cannot '
    "describe reliably from the given material. If any field is not confident, "
    'put in "requested_page" the exact file name of the page whose source would '
    "help most; it must be one of the page names in the context, otherwise null."
)


def _clean(value) -> str | None:
    """Render one database value as text, or None when it is empty."""
    if value is None:
        return None

    if isinstance(value, datetime):
        return value.isoformat(sep=" ")

    if isinstance(value, date):
        return value.isoformat()

    text = str(value).strip()

    return text or None


def _error_message(exc: BaseException) -> str:
    """Exception type plus message, e.g. ``httpx.ConnectError: ...``.

    ``str(exc)`` alone loses the class, which makes a failure like a DNS error
    impossible to tell apart from a failed database write.
    """
    cls = type(exc)
    name = cls.__name__

    if cls.__module__ not in ("builtins", "__main__"):
        name = f"{cls.__module__}.{name}"

    return f"{name}: {exc}"


def _label(row: dict, keys: tuple[str, ...], fallback: str) -> str:
    """First non-empty value among ``keys``, else ``fallback``."""
    for key in keys:
        text = _clean(row.get(key))
        if text is not None:
            return text

    return fallback


def _details(row: dict, label_keys: tuple[str, ...]) -> str:
    """``key=value`` pairs of every non-empty column that is not the label."""
    return ", ".join(
        f"{key}={text}"
        for key, value in row.items()
        if key not in label_keys and (text := _clean(value)) is not None
    )


def _numbered_section(
    rows: list[dict],
    label_keys: tuple[str, ...],
    fallback_prefix: str,
    empty_message: str,
) -> str:
    """One numbered line per row: its label plus the remaining columns."""
    if not rows:
        return empty_message

    lines: list[str] = []

    for index, row in enumerate(rows, start=1):
        label = _label(row, label_keys, f"{fallback_prefix} {index}")
        details = _details(row, label_keys)
        lines.append(f"{index}. {label}" + (f" — {details}" if details else ""))

    return "\n".join(lines)


def _information_section(information: dict) -> str:
    """`MIS_Tables` columns as a bullet list."""
    lines = [
        f"- {key}: {text}"
        for key, value in information.items()
        if (text := _clean(value)) is not None
    ]

    return "\n".join(lines) or "(no columns recorded)"


def _page_names(values: list[str], limit: int) -> str:
    """Comma-separated names capped at ``limit``, with a count of the rest."""
    if not values:
        return "(none)"

    text = ", ".join(values[:limit])

    if len(values) > limit:
        text += f" … (+{len(values) - limit} more)"

    return text


def _relations_section(relations: tuple[list[str], list[str], list[str]] | None) -> str:
    """Read/write/other page names, capped per action, or a note when the graph
    has no Table node. The content of one write page is sent separately (see
    ``_write_page_content_section``).
    """
    if relations is None:
        return "(no Table node for this table in the graph)"

    lines = [
        f"{title}: {_page_names(values, limit)}"
        for title, values, limit in zip(
            ("Read", "Write", "Other"),
            relations,
            (MAX_READ_RELATIONS, MAX_WRITE_RELATIONS, MAX_OTHER_RELATIONS),
        )
    ]

    return "\n".join(lines)


def _page_content(row: dict) -> str | None:
    """The row's ``content`` column, matched case-insensitively, or None."""
    for key, value in row.items():
        if key.lower() == "content":
            return _clean(value)

    return None


def _page_source(page_name: str) -> str | None:
    """All ``PageContent.content`` of one page, or None when it has none."""
    contents = [
        text
        for item in page_service.get_pages_by_name(page_name)
        for row in item["content"]
        if (text := _page_content(row)) is not None
    ]

    return "\n\n".join(contents) or None


def _write_page_content_section(
    relations: tuple[list[str], list[str], list[str]] | None,
) -> tuple[str, str | None]:
    """``PageContent.content`` of one write page, not every write file name.

    Write pages are tried in order and the first one that actually has content
    wins, so a page without a ``PageContent`` row does not leave the section
    empty while a sibling page has code. At most ``MAX_WRITE_RELATIONS`` pages
    are tried, keeping the block prompt-sized; rows come from the pages route,
    so no SQL lives here. Also returns the page name that was included, so the
    description job does not add the same source twice.
    """
    if relations is None or not relations[1]:
        return "## Write page content\n(no write page for this table)", None

    write_pages = relations[1][:MAX_WRITE_RELATIONS]

    for page_name in write_pages:
        source = _page_source(page_name)

        if source is not None:
            return f"## Write page content ({page_name})\n{source}", page_name

    return (
        f"## Write page content ({write_pages[0]})\n"
        "(no content recorded for this write page)",
        None,
    )


def _build_context(
    table_name: str,
) -> tuple[str, str | None, tuple[list[str], list[str], list[str]] | None] | None:
    """Context text, the write page it includes and the raw relations, or None.

    The extra values let the description job add pages without repeating the
    one already in the text or re-querying the graph.
    """
    information = table_service.get_table_information_service(table_name)

    if information is None:
        return None

    fields = table_service.get_table_fields_service(table_name)
    relations = table_service.get_table_relations_service(table_name)
    mappings = table_service.get_field_data_mappings_service(table_name)
    write_section, included_page = _write_page_content_section(relations)

    field_labels = ("FieldName", "name")
    mapping_labels = ("FieldName", "name")

    context = "\n\n".join(
        [
            f"Table: {table_name}",
            "## Table information\n" + _information_section(information),
            f"## Fields ({len(fields)})\n"
            + _numbered_section(
                fields, field_labels, "field", "(no fields recorded for this table)"
            ),
            "## System pages using this table\n" + _relations_section(relations),
            write_section,
            f"## Field data mappings ({len(mappings)})\n"
            + _numbered_section(
                mappings,
                mapping_labels,
                "mapping",
                "(no field data mappings recorded for this table)",
            ),
        ]
    )

    return context, included_page, relations


def build_table_context(table_name: str) -> str | None:
    """Return one AI-ready context block for ``table_name``, or None.

    None means MariaDB has no ``MIS_Tables`` row for the name; the caller
    decides whether that is a 404. The other lookups always run, so tables that
    only live in one store still produce a useful block.
    """
    built = _build_context(table_name)

    return None if built is None else built[0]


def run_table_context_job(job_id: str, table_name: str) -> None:
    """Document a table's fields with the LLM, keeping the stream in the registry.

    Every chunk is stored as it arrives, so a RUNNING job already reports the
    partial answer. A failure is recorded instead of escaping: nobody is
    waiting on this task's return value.
    """
    def _is_null_or_empty(t):
        return  (t == "null" or t == "" or t is None)

    job_registry.registry.start(job_id)

    try:
        no_document_fields = []
        fields=table_service.get_table_fields_service(table_name)

        for f in fields:
            if _is_null_or_empty(f["description"]) :
                no_document_fields.append(f['FieldName'])

        logger.info(f"DOCUMENTOR:fields with no document {no_document_fields}")

        context = build_table_context(table_name)

        a = ai_client.query_llm_stream("""You are a database documentation assistant.

Your task is to generate a short, clear Persian description for each database field.

## Instructions

1. Analyze the provided fields and their metadata.
2. Use the provided context to understand the purpose and usage of each field.
3. Generate a concise Persian description for every field.
4. Each description must contain no more than 4 Persian words.
5. Prefer 3-4 meaningful Persian words whenever possible.
6. Use existing field descriptions, field names, data types, relationships, and context as evidence.
7. Do not invent functionality or assume meanings that are not supported by the available information.
8. If a field's purpose cannot be determined, use "کاربرد نامشخص".
9. Preserve the original field name exactly.
10. Do not skip any fields, even if their names are unclear.
11. Do not merge fields with identical names. Treat each field independently.

## Confidence Score

For each field, provide a confidence score from 0 to 100.

The score represents how confident you are that the generated description accurately reflects the actual purpose of the field.

Use these guidelines:

- 90-100: Strong evidence from field metadata and context.
- 70-89: Good evidence, with minor ambiguity.
- 40-69: Partial evidence; multiple interpretations are possible.
- 1-39: Very weak evidence; the description is mostly uncertain.
- 0: No meaningful evidence to determine the field's purpose.

Do not assign high confidence based only on a familiar field name.

If the description is "کاربرد نامشخص", confidence should normally be 0-20.

## Output Requirements

Return ONLY valid JSON.

Use this exact structure:

{
  "fields": [
    {
      "field_name": "FieldName",
      "description": "توضیح کوتاه فارسی",
      "confidence": 95
    }
  ]
}

Additional requirements:

- confidence must be an integer between 0 and 100.
- Do not return field IDs.
- Preserve field names exactly.
- Do not include Markdown, code fences, explanations, comments, or additional text outside the JSON.
- The number of output items must exactly match the number of input fields.""",f"""Generate short Persian documentation for the following database fields.

## Fields

{no_document_fields}

## Context

{context}

Return the JSON using the exact output structure defined in the system prompt.""",1)

        while True :
            try :
                j=a.__next__()
            except StopIteration:
                break
            logger.info(str(j))
            job_registry.registry.append(job_id, str(j))
    except Exception as exc:
        logger.exception("DOCUMENTOR: job %s failed for table %s", job_id, table_name)
        job_registry.registry.fail(job_id, _error_message(exc))
    else:
        job_registry.registry.complete(job_id)


# The batch job gives up after this many field failures in a row, so one broken
# field (or a dead LLM gateway) cannot spin through the whole database.
MAX_CONSECUTIVE_FAILURES = 5

# The LLM gateway is shared with other callers, so the batch pauses before each
# next field and backs off longer after a failed one.
FIELD_DELAY_SECONDS = 1
ERROR_DELAY_SECONDS = 5


def fetch_undocumented_fields() -> list[dict]:
    """Every row behind ``/api/v1/tables/fields/without-description/``.

    That service is paginated with ``limit``/``offset`` (page size from
    ``settings.PAGINATIONSIZE``), so the pages are walked manually until the
    repository reports no more. All rows are collected **before** any
    description is written: writing while paging would remove rows from the
    filter and shift the offsets, silently skipping fields.
    """
    page_size = settings.PAGINATIONSIZE
    fields: list[dict] = []
    offset = 0

    while True:
        result = table_service.get_fields_without_description_service(
            limit=page_size, offset=offset
        )
        items = result.get("items", []) if isinstance(result, dict) else list(result)
        fields.extend(items)

        if not items:
            return fields

        if not isinstance(result, dict) or not result.get("has_more_page"):
            return fields

        offset += page_size


def start_all_tables_job() -> str | None:
    """Register a "document every field" job, or None when one is active."""
    return job_registry.registry.create_batch()


def parse_descriptions(text: str) -> dict[str, str]:
    """Field name -> description from one LLM answer.

    The prompt asks for raw JSON, but a model may still wrap it in a code fence
    or add a sentence around it, so the object is extracted before decoding.
    """
    if not text:
        return {}

    cleaned = text.strip()

    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```[a-zA-Z]*\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned).strip()

    start, end = cleaned.find("{"), cleaned.rfind("}")

    if start == -1 or end <= start:
        return {}

    try:
        payload = json.loads(cleaned[start : end + 1])
    except json.JSONDecodeError:
        return {}

    items = payload.get("fields") if isinstance(payload, dict) else None

    if not isinstance(items, list):
        return {}

    descriptions: dict[str, str] = {}

    for item in items:
        if not isinstance(item, dict):
            continue

        field_name = _clean(item.get("field_name"))
        description = _clean(item.get("description"))

        if field_name is None or description is None:
            continue

        # Values that still count as "no description" would be written and then
        # picked up again by the next run, so they are dropped here.
        if description in _EMPTY_DESCRIPTIONS or description.lower() == "null":
            continue

        descriptions[field_name] = description

    return descriptions


def _save_table_descriptions(
    table_name: str,
    pending_fields: set[str],
    result: str | None,
) -> set[str]:
    """Parse one LLM answer and write its descriptions to ``MIS_TableFields``.

    Only fields that were undocumented for ``table_name`` are written, even if
    the answer contains more. Returns the field names that were saved. Raises
    ValueError when the answer has nothing usable, so the field counts as a
    failed field and the batch moves on.
    """
    descriptions = {
        field_name: description
        for field_name, description in parse_descriptions(result or "").items()
        if field_name in pending_fields
    }

    if not descriptions:
        raise ValueError(
            "the LLM answer contained no description for the requested fields"
        )

    table_service.set_field_descriptions_service(table_name, descriptions)

    return set(descriptions)


def _abort_after_failures(registry: job_registry.JobRegistry, job_id: str) -> bool:
    """End the batch when the failure streak is too long; True means stop."""
    snapshot = registry.get_batch(job_id)

    if snapshot is None or snapshot["consecutive_errors"] < MAX_CONSECUTIVE_FAILURES:
        return False

    registry.fail_batch(
        job_id,
        f"Stopped after {MAX_CONSECUTIVE_FAILURES} consecutive field failures. "
        f"Last error: {snapshot['log'][-1]['error']}",
    )
    logger.error(
        "DOCUMENTOR: batch %s stopped after %d consecutive failures",
        job_id,
        MAX_CONSECUTIVE_FAILURES,
    )

    return True


def run_all_tables_job(job_id: str) -> None:
    """Document every field that still has no description, field by field.

    The work list is the paginated ``/tables/fields/without-description/``
    service, read page by page before any write. For each field row its
    ``TableName`` is passed to ``run_table_context_job`` exactly as the
    per-table route does, the answer is parsed and the descriptions are written
    to ``MIS_TableFields``.

    A field that fails is logged and the batch moves on; after
    ``MAX_CONSECUTIVE_FAILURES`` failures in a row the batch stops itself as
    ``failed``. A stop request ends it as ``stopped`` once the field in progress
    is finished. Failures never escape: nobody waits on this task's return
    value.

    Fields are processed strictly one at a time in this single background task,
    with no worker pool or extra thread. There is a short pause before each next
    field (``FIELD_DELAY_SECONDS``) and a longer one after a failure
    (``ERROR_DELAY_SECONDS``).
    """
    registry = job_registry.registry
    registry.start_batch(job_id)

    try:
        rows = fetch_undocumented_fields()
        registry.set_batch_total(job_id, len(rows))
        logger.info("DOCUMENTOR: batch %s will document %d fields", job_id, len(rows))

        # Fields that were undocumented when the list was collected. One answer
        # usually describes several of them, so the saved ones are remembered
        # and their own rows are not sent to the LLM again.
        pending_by_table: dict[str, set[str]] = {}

        for row in rows:
            table_name = _clean(row.get("TableName"))
            field_name = _clean(row.get("FieldName"))

            if table_name is not None and field_name is not None:
                pending_by_table.setdefault(table_name, set()).add(field_name)

        written_by_table: dict[str, set[str]] = {}
        last_failed = False

        for index, row in enumerate(rows):
            if registry.batch_stop_requested(job_id):
                break

            if index:
                time.sleep(ERROR_DELAY_SECONDS if last_failed else FIELD_DELAY_SECONDS)

            table_name = _clean(row.get("TableName"))
            field_name = _clean(row.get("FieldName"))
            registry.set_batch_current(job_id, table_name, field_name)

            if table_name is None or field_name is None:
                logger.warning("DOCUMENTOR: field row without table/field name: %s", row)
                registry.record_batch_field(
                    job_id,
                    table_name,
                    field_name,
                    job_registry.FAILED,
                    None,
                    "field row has no TableName or FieldName",
                )

                if _abort_after_failures(registry, job_id):
                    return

                last_failed = True
                continue

            if field_name in written_by_table.get(table_name, set()):
                registry.record_batch_field(
                    job_id, table_name, field_name, job_registry.COMPLETED, None
                )
                last_failed = False
                continue

            table_job_id = registry.create(table_name)
            run_table_context_job(table_job_id, table_name)
            table_job = registry.get(table_job_id)

            if table_job is None or table_job["status"] != job_registry.COMPLETED:
                error = (table_job or {}).get("error") or "table documentation failed"
                logger.warning(
                    "DOCUMENTOR: batch %s failed on %s.%s: %s",
                    job_id,
                    table_name,
                    field_name,
                    error,
                )
                registry.record_batch_field(
                    job_id, table_name, field_name, job_registry.FAILED, table_job_id, error
                )

                if _abort_after_failures(registry, job_id):
                    return

                last_failed = True
                continue

            try:
                saved = _save_table_descriptions(
                    table_name, pending_by_table[table_name], table_job["result"]
                )
            except Exception as exc:
                logger.exception(
                    "DOCUMENTOR: batch %s could not save descriptions for %s.%s",
                    job_id,
                    table_name,
                    field_name,
                )
                registry.record_batch_field(
                    job_id,
                    table_name,
                    field_name,
                    job_registry.FAILED,
                    table_job_id,
                    _error_message(exc),
                )

                if _abort_after_failures(registry, job_id):
                    return

                last_failed = True
                continue

            written_by_table.setdefault(table_name, set()).update(saved)
            logger.info(
                "DOCUMENTOR: batch %s saved %d descriptions for table %s",
                job_id,
                len(saved),
                table_name,
            )

            if field_name in saved:
                registry.record_batch_field(
                    job_id, table_name, field_name, job_registry.COMPLETED, table_job_id
                )
                last_failed = False
            else:
                registry.record_batch_field(
                    job_id,
                    table_name,
                    field_name,
                    job_registry.FAILED,
                    table_job_id,
                    f"the LLM answer did not describe field '{field_name}'",
                )
                last_failed = True

            if _abort_after_failures(registry, job_id):
                return
    except Exception as exc:
        logger.exception("DOCUMENTOR: batch job %s failed", job_id)
        registry.fail_batch(job_id, _error_message(exc))
    else:
        if registry.batch_stop_requested(job_id):
            registry.stop_batch(job_id, "Stopped by request before the next field.")
            logger.info("DOCUMENTOR: batch %s stopped by request", job_id)
        else:
            registry.complete_batch(job_id)
            logger.info("DOCUMENTOR: batch %s completed", job_id)
