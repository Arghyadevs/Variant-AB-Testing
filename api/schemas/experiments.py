"""Experiment, event, CSV and planner request models."""

from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ExperimentIn(BaseModel):
    experiment_id: str = Field(min_length=1, max_length=200)
    name: str = Field(min_length=1, max_length=250)
    description: str = Field(default="", max_length=2000)
    control: str = Field(min_length=1, max_length=200)
    treatment: str = Field(min_length=1, max_length=200)
    primary_metric: str = Field(default="conversion", min_length=1, max_length=200)
    treatment_allocation: float = Field(default=0.5, gt=0, lt=1)


ParticipantCount = Annotated[int, Field(strict=True, ge=2, le=2_147_483_647)]


class AnalysisPlanIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    alpha: float = Field(ge=.001, le=.2, allow_inf_nan=False)
    target_sample_size: ParticipantCount
    observation_window_hours: int = Field(strict=True, ge=1, le=8_760)
    checkpoints: list[ParticipantCount] = Field(min_length=1, max_length=4)

    @model_validator(mode="after")
    def validate_checkpoints(self):
        if any(previous >= current for previous, current in zip(self.checkpoints, self.checkpoints[1:])):
            raise ValueError("Checkpoint participant counts must be strictly increasing")
        if self.checkpoints[-1] != self.target_sample_size:
            raise ValueError("The final checkpoint must equal the target sample size")
        return self


class SavedAnalysisPlan(AnalysisPlanIn):
    locked_at: datetime | None


class AnalysisPlanView(BaseModel):
    status: str
    primary_metric: str
    treatment_allocation: float
    plan: SavedAnalysisPlan | None


class EventIn(BaseModel):
    event_id: str = Field(min_length=1, max_length=200)
    experiment_id: str = Field(min_length=1, max_length=200)
    user_id: str = Field(min_length=1, max_length=200)
    event_type: str = Field(min_length=1, max_length=200)
    value: float = Field(default=1.0, ge=0, allow_inf_nan=False)


class CSVIn(BaseModel):
    csv: str = Field(min_length=1, max_length=180000)


class PlannerIn(BaseModel):
    baseline: float = Field(gt=0, lt=1, allow_inf_nan=False)
    mde: float = Field(gt=0, lt=1, allow_inf_nan=False)
    alpha: float = Field(default=.05, ge=.001, le=.2, allow_inf_nan=False)
    power: float = Field(default=.8, gt=.5, lt=.999, allow_inf_nan=False)
    allocation: float = Field(default=.5, ge=.05, le=.95, allow_inf_nan=False)


class Assignment(BaseModel):
    experiment_id: str=Field(min_length=1,max_length=96)
    user_id: str=Field(min_length=1,max_length=200)
