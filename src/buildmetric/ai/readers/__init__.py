"""What the AI reads of a project, one module for each thing: the sheets of a file, a door and
window schedule, the names and tags of a plan, the general notes, the BOQ items.

Each module has ``steps(project)``, which says what would be asked and sent (it sends nothing),
and ``read(step, project, gateway, so_far)``, which asks, checks the answers by code and returns
proposals. What the drawing reader already knows is not asked."""
