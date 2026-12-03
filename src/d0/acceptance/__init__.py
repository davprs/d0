# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0

"""Exhaustive acceptance evidence contracts and execution helpers."""

from d0.acceptance.matrix import ExpectedMatrix, Selection, configuration_id
from d0.acceptance.results import AggregationError, aggregate_results

__all__ = [
    "AggregationError",
    "ExpectedMatrix",
    "Selection",
    "aggregate_results",
    "configuration_id",
]
