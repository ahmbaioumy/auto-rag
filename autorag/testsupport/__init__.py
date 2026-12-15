"""Test-only and proof-only fixtures for AutoRAG (excluded from packaging)."""

from autorag.testsupport.egress_fixtures import (
    evaluate_soak_pass_marks,
    run_engine_self_halt_worker,
)
from autorag.testsupport.tds_fixtures import (
    LoopbackTdsTlsServer,
    _generate_ephemeral_ca_and_server_cert,
    measure_bytes_to_other_dest,
)

__all__ = [
    "LoopbackTdsTlsServer",
    "_generate_ephemeral_ca_and_server_cert",
    "evaluate_soak_pass_marks",
    "measure_bytes_to_other_dest",
    "run_engine_self_halt_worker",
]
