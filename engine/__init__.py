"""DDI engine (lane P2): pair lookup over one DDI-TABLE-SCHEMA-v1 folder. Pure stdlib."""
from .core import Engine, load, classify_form, form_condition_met, discover_table_dir

__all__ = ["Engine", "load", "classify_form", "form_condition_met", "discover_table_dir"]
