"""
pytest configuration for reasoning-chain tests.
"""

import pytest

pytest_plugins = []


def pytest_configure(config):
    config.addinivalue_line("markers", "slow: marks tests as slow")
