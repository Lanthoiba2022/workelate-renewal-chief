"""The parts of the benchmark harness behind ``chief bench``.

``results`` holds the immutable result types, ``selection`` chooses the
records whose arrival is timed, ``warm`` and ``cold`` take the in-process and
child-process measurements, ``guards`` compares outputs and runs the checker,
``runner`` puts one complete report together and ``report`` renders it. The
public entry point remains :mod:`chief.bench`.
"""

from __future__ import annotations
