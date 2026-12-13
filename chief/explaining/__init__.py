"""The parts of :mod:`chief.explain`, which is the public entry point.

* :mod:`~chief.explaining.case` reads one authorised answer with its trace.
* :mod:`~chief.explaining.model` builds the explanation as plain data.
* :mod:`~chief.explaining.claims` states the record behind each claim.
* :mod:`~chief.explaining.aside` groups the records that were set aside and
  picks the one most likely to mislead.
* :mod:`~chief.explaining.render` turns the data into text for a terminal.
"""

from __future__ import annotations
