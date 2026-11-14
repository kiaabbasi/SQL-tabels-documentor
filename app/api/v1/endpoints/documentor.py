from fastapi import APIRouter, BackgroundTasks, HTTPException

from app.core import job_registry
from app.core.services import documentor_service, table_service

router = APIRouter(prefix="/documentor", tags=["Documentor"])


@router.post("/all/start/")
def start_document_all_job(background_tasks: BackgroundTasks):
    """Start the background job that documents every undocumented field.

    There is only one such job. The work list is the paginated
    `/tables/fields/without-description/` service; each field passes its table
    to the same per-table documentor job and the parsed answer is written to
    `MIS_TableFields`. The state is returned immediately (status `pending`);
    poll `GET /all/` for progress. Starting again while it is pending or
    running is refused with 409.
    """
    job_id = documentor_service.start_all_tables_job()

    if job_id is None:
        raise HTTPException(
            status_code=409,
            detail="A documentation job is already running.",
        )

    background_tasks.add_task(documentor_service.run_all_tables_job, job_id)

    return job_registry.registry.get_batch(job_id)


@router.get("/all/")
def get_document_all_job():
    """Progress, stop flag and per-field log of the documentor batch job.

    ``current_table`` and ``current_field`` are the field being documented right
    now, ``done`` counts finished fields (``failed`` of them failed) and ``log``
    has one entry per finished field with the id of its per-table job, whose
    full LLM answer is available from `GET /jobs/{job_id}/`.
    """
    job = job_registry.registry.get_batch()

    if job is None:
        raise HTTPException(
            status_code=404,
            detail="No documentation job has been started.",
        )

    return job


@router.post("/all/stop/")
def stop_document_all_job():
    """Ask the batch job to stop after the field it is currently documenting.

    Idempotent: stopping a finished job returns its current state unchanged.
    """
    job = job_registry.registry.request_batch_stop()

    if job is None:
        raise HTTPException(
            status_code=404,
            detail="No documentation job has been started.",
        )

    return job


@router.get("/{table_name}/context/")
def get_table_context(table_name: str):
    """Return one human-readable context block about a table, ready for an AI prompt."""
    context = documentor_service.build_table_context(table_name)

    if context is None:
        raise HTTPException(status_code=404, detail=f"Table '{table_name}' does not exist.")

    return {
        "table": table_name,
        "context": context,
    }


@router.get("/jobs/{job_id}/")
def get_document_job(job_id: str):
    """Return the current state of one documentor job.

    ``status`` is "pending", "running", "completed" or "failed". ``result`` holds
    the LLM answer received so far (partial while running, null while pending)
    and ``error`` the failure message, if any.
    """
    job = job_registry.registry.get(job_id)

    if job is None:
        raise HTTPException(status_code=404, detail=f"Job '{job_id}' does not exist.")

    return job


@router.get("/{table_name}/start_documentor/")
def create_document_table_job(table_name: str, background_tasks: BackgroundTasks):
    
    t = table_service.get_table_information_service(table_name)

    if t is None:
        raise HTTPException(status_code=404, detail=f"Table '{table_name}' does not exist.")

    job_id = job_registry.registry.create(table_name)
    background_tasks.add_task(documentor_service.run_table_context_job, job_id, table_name)

    return {
        "table": table_name,
        "job_id": job_id,
    }
