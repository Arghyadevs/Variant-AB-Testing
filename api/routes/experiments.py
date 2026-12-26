"""Workspace-scoped experiment lifecycle, reporting and ingestion."""

from math import isfinite

from fastapi import APIRouter, Depends, HTTPException

from api.dependencies.workspaces import context, editor, get_store
from api.schemas.experiments import AnalysisPlanIn, AnalysisPlanView, ExperimentIn, EventIn, CSVIn
from api.services.errors import run
from api.services.import_csv import parse_csv

router = APIRouter()


@router.get("/experiments")
def list_experiments(ctx=Depends(context),db=Depends(get_store)):
    return run(db.experiment_list,ctx["wid"])


@router.post("/experiments",status_code=201)
def create_experiment(payload:ExperimentIn,ctx=Depends(editor),db=Depends(get_store)):
    return run(db.experiment_create,ctx["wid"],ctx["uid"],payload.model_dump())


@router.post("/experiments/{eid}/status/{status}")
def transition(eid:str,status:str,ctx=Depends(editor),db=Depends(get_store)):
    return run(db.experiment_transition,ctx["wid"],ctx["uid"],eid,status)


@router.get("/experiments/{eid}/analysis-plan", response_model=AnalysisPlanView)
def analysis_plan(eid: str, ctx=Depends(context), db=Depends(get_store)):
    return run(db.experiment_analysis_plan, ctx["wid"], eid)


@router.put("/experiments/{eid}/analysis-plan", response_model=AnalysisPlanView)
def save_analysis_plan(eid: str, payload: AnalysisPlanIn, ctx=Depends(editor), db=Depends(get_store)):
    return run(db.save_experiment_analysis_plan, ctx["wid"], ctx["uid"], eid, payload.model_dump())


@router.get("/experiments/{eid}/report")
def report(eid:str,alpha:float=.05,ctx=Depends(context),db=Depends(get_store)):
    if not isfinite(alpha) or not 0<alpha<1:
        raise HTTPException(400,"alpha must be between 0 and 1")
    return run(db.experiment_report,ctx["wid"],eid,alpha)


@router.post("/experiments/{eid}/assign/{participant}")
def assign(eid:str,participant:str,ctx=Depends(editor),db=Depends(get_store)):
    return run(db.experiment_assign,ctx["wid"],eid,participant)


@router.post("/events",status_code=201)
def event(payload:EventIn,ctx=Depends(editor),db=Depends(get_store)):
    return run(db.experiment_event,ctx["wid"],payload.model_dump())


@router.post("/experiments/{eid}/import")
def import_csv(eid:str,payload:CSVIn,ctx=Depends(editor),db=Depends(get_store)):
    return run(db.experiment_import,ctx["wid"],ctx["uid"],eid,run(parse_csv,payload.csv))
