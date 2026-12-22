"""Pydantic models: the ReportSpec (Claude's structured output) and API DTOs.

Structured-output limits shape ReportSpec: no recursive schemas, no numeric/length
constraints, no free-form dicts. Ranges and references are checked in
services/validate.py instead.
"""
from typing import Literal, Optional, Union

from pydantic import BaseModel, ConfigDict


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


Cell = Union[float, str, bool, None]


class Column(Strict):
    id: str
    label: str
    type: Literal["number", "string", "date", "boolean"]
    unit: Optional[str]
    formula: Optional[str]
    editable: bool


class Dataset(Strict):
    id: str
    label: str
    source: str
    columns: list[Column]
    rows: list[list[Cell]]


class Parameter(Strict):
    id: str
    label: str
    value: float
    kind: Literal["assumption", "target", "threshold"]
    unit: Optional[str]
    control: Literal["number", "percent", "slider"]
    min: Optional[float]
    max: Optional[float]
    step: Optional[float]
    rationale: str


class Metric(Strict):
    id: str
    label: str
    formula: str
    format: Literal["number", "integer", "currency", "percent"]
    unit: Optional[str]
    decimals: int
    description: str


class Widget(Strict):
    id: str
    type: Literal["kpi", "chart", "table", "text"]
    title: str
    span: int
    metric_id: Optional[str]
    compare_metric_id: Optional[str]
    good_direction: Optional[Literal["up", "down"]]
    chart_type: Optional[Literal["line", "bar", "stacked_bar", "area", "pie", "scatter"]]
    dataset_id: Optional[str]
    x: Optional[str]
    y: Optional[list[str]]
    group_by: Optional[str]
    aggregate: Optional[Literal["none", "sum", "avg", "min", "max", "count"]]
    filter: Optional[str]
    columns: Optional[list[str]]
    sort_by: Optional[str]
    sort_dir: Optional[Literal["asc", "desc"]]
    limit: Optional[int]
    markdown: Optional[str]


class Section(Strict):
    id: str
    title: str
    description: Optional[str]
    widgets: list[Widget]


class SourceNote(Strict):
    attachment: str
    used_for: str


class ReportSpec(Strict):
    schema_version: Literal["1"]
    title: str
    summary: str
    datasets: list[Dataset]
    parameters: list[Parameter]
    metrics: list[Metric]
    sections: list[Section]
    sources: list[SourceNote]
    warnings: list[str]


# ---- narrative refresh (structured output) ----

class NarrativeWidget(Strict):
    id: str
    markdown: str


class NarrativeUpdate(Strict):
    widgets: list[NarrativeWidget]


# ---- API DTOs ----

class PreviewItem(BaseModel):
    label: str
    value: str


class PatchDashboard(BaseModel):
    version: int
    title: Optional[str] = None
    spec: Optional[dict] = None
    narrative_basis: Optional[dict[str, Optional[float]]] = None
    preview: Optional[list[PreviewItem]] = None


class RegenerateBody(BaseModel):
    extra_instruction: Optional[str] = None


class NarrativeBody(BaseModel):
    version: int
    # Computed in the browser (the backend does not evaluate formulas):
    values: dict[str, str] = {}                      # metric_id -> formatted value
    basis: dict[str, Optional[float]] = {}           # metric_id -> raw value


class RestoreBody(BaseModel):
    version: int


class ConnectBody(BaseModel):
    api_key: str


# ---- Excel export: values computed in the browser (the backend does not evaluate formulas) ----

class XMetric(BaseModel):
    id: str
    label: str
    value: Cell = None           # raw value; null when blank or on error
    text: str                    # as shown on the dashboard
    format: Literal["number", "integer", "currency", "percent"]
    unit: Optional[str] = None
    decimals: int = 0
    formula: str = ""
    description: str = ""
    error: Optional[str] = None


class XParam(BaseModel):
    id: str
    label: str
    value: float
    text: str
    kind: str
    unit: Optional[str] = None
    percent: bool = False        # stored as a fraction (0.12 = 12 %)
    min: Optional[float] = None
    max: Optional[float] = None
    rationale: str = ""


class XColumn(BaseModel):
    id: str
    label: str
    type: Literal["number", "string", "date", "boolean"]
    unit: Optional[str] = None
    formula: Optional[str] = None
    editable: bool = False
    error: Optional[str] = None


class XDataset(BaseModel):
    id: str
    label: str
    source: str = ""
    columns: list[XColumn]
    rows: list[list[Cell]]       # every column, computed ones included


class XWidget(BaseModel):
    id: str
    section: str
    type: Literal["kpi", "chart", "table", "text"]
    title: str
    error: Optional[str] = None
    # kpi
    metric_id: Optional[str] = None
    compare_metric_id: Optional[str] = None
    # chart / table: the data as shown (filtered, grouped, aggregated, sorted)
    chart_type: Optional[str] = None
    dataset_id: Optional[str] = None
    settings: str = ""           # human-readable: x, y, group by, aggregate, filter, sort
    headers: list[str] = []
    rows: list[list[Cell]] = []
    # text: placeholders replaced by their current values
    text: Optional[str] = None
    stale: bool = False


class XSection(BaseModel):
    title: str
    description: Optional[str] = None


class ExportBody(BaseModel):
    target: Literal["download", "onedrive"]
    version: int                 # the saved version these values were computed from
    summary: str = ""
    parameters: list[XParam] = []
    metrics: list[XMetric] = []
    sections: list[XSection] = []
    widgets: list[XWidget] = []
    datasets: list[XDataset] = []
    sources: list[SourceNote] = []
    warnings: list[str] = []
