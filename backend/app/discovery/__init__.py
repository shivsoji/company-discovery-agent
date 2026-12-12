"""Company Discovery Agent (GrowthOS A1).

Pipeline, in the order the design notes require (§3.7):

    plan -> collect -> normalise -> dedupe -> merge + confidence -> filter
         -> write (company + provenance in one transaction) -> events

Mostly deterministic code. See README.md in this folder for the architecture.
"""
from .runner import collect, resolve, run_discovery
from .schemas import DiscoveryInput, DiscoveryOutput, ICPCriteria

__all__ = ["DiscoveryInput", "DiscoveryOutput", "ICPCriteria", "collect", "resolve", "run_discovery"]
