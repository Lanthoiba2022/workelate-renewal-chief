"""The parts of ``chief.replay``: scenes, narration, proofs and rendering.

``chief.replay`` is the entry point and re-exports the public functions;
these modules only split the work along its natural seams:

* :mod:`chief.replaying.common` - shared names, limits and JSON cleaning;
* :mod:`chief.replaying.scene` - choosing the task, answering one request
  with its evidence, and short labels for records;
* :mod:`chief.replaying.story` - the state of each area and what changed;
* :mod:`chief.replaying.twice` - answering every request twice;
* :mod:`chief.replaying.live` - later records delivered twice, out of order
  and corrected;
* :mod:`chief.replaying.render` - the text a terminal shows.
"""

from __future__ import annotations
