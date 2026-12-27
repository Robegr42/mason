"""Recorridos mínimos de datos, sin CLI ni runner ficticio."""
from .txt import (PipelineResult, SplitAssignment, run_pipeline,
                  run_pipeline_yaml)

__all__ = ["PipelineResult", "SplitAssignment", "run_pipeline",
           "run_pipeline_yaml"]
