"""Las fórmulas que sustituyen a scipy.stats dan exactamente lo mismo."""

from __future__ import annotations

import subprocess
import sys

import numpy as np
from scipy import stats

from toolbox import bid_war, opta_points_v2, understat


def test_norm_cdf_identica():
    xs = np.linspace(-9.0, 9.0, 2001)
    assert np.array_equal(bid_war._norm_cdf(xs), stats.norm.cdf(xs))
    assert np.array_equal(opta_points_v2._norm_cdf(xs), stats.norm.cdf(xs))


def test_poisson_pmf_identica():
    goals = np.arange(10)
    for mu in (0.0, 0.05, 0.4, 1.1, 1.7, 2.9, 4.5, 8.0):
        assert np.allclose(understat.poisson_pmf(goals, mu), stats.poisson.pmf(goals, mu), rtol=0, atol=1e-15)


def test_el_servidor_no_carga_scipy_stats():
    code = "import sys, server; print('scipy.stats' in sys.modules)"
    out = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        timeout=180,
        env={**__import__("os").environ, "FANTASY_OFFLINE": "1"},
    )
    assert out.stdout.strip().splitlines()[-1] == "False", out.stderr[-2000:]
