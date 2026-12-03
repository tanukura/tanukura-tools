"""Backwards-compatibility shim for `savage_web.workflows.inbound_mx_proxy` (use `web_weaver.workflows.inbound_mx_proxy`)."""

from __future__ import annotations

import importlib
import sys

sys.modules[__name__] = importlib.import_module("web_weaver.workflows.inbound_mx_proxy")