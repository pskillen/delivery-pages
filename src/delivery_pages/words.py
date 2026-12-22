"""The words a record may use, and how long its texts may be."""

RECORD_NAME = "delivery.yaml"

STEP_KINDS = ("build", "research", "design", "plan", "owner", "external")
LEADS = ("planner", "builder")

TODO, ACTIVE, NEEDS_YOU, BLOCKED, DONE, PARKED, DROPPED = STATUSES = (
    "todo",
    "active",
    "needs-you",
    "blocked",
    "done",
    "parked",
    "dropped",
)
HOLDS = (BLOCKED, PARKED, DROPPED)  # What a build step can be, on top of its stages.
SETTLED = (DONE, PARKED, DROPPED)

STAGES = ("plan", "build", "check", "fix")
FAILED = "failed"
STAGE_STATES = {
    "plan": (TODO, ACTIVE, DONE),
    "build": (TODO, ACTIVE, DONE),
    "check": (TODO, ACTIVE, FAILED, DONE),
    "fix": (ACTIVE, DONE),
}
DID = (*STAGES, "research", "design")

OPEN, ANSWERED, WITHDRAWN = ASK_STATES = ("open", "answered", "withdrawn")

DOC_KINDS = (
    "plan",
    "design",
    "brief",
    "report",
    "test-plan",
    "mock-up",
    "screenshots",
    "decision-log",
    "note",
)
DRAFT, REVIEW, APPROVED, READ = DOC_STATES = ("draft", "review", "approved", "read")
READERS = ("owner", "agents")

# A fix round from this one on is a sign that something other than the code is wrong.
WARN_FROM_ROUND = 3

# Longest text allowed, in characters: (section, field) -> limit.
LIMITS = {
    ("delivery", "title"): 60,
    ("phase", "title"): 48,
    ("phase", "milestone"): 40,
    ("step", "title"): 48,
    ("step", "outcome"): 140,
    ("step", "failure"): 140,
    ("step", "blocked-by"): 100,
    ("run", "agent"): 24,
    ("ask", "text"): 140,
    ("ask", "recommend"): 100,
    ("ask", "why"): 200,
    ("ask", "answer"): 200,
    ("doc", "title"): 60,
    ("update", "text"): 140,
}


def spoken(kind: str) -> str:
    """A document's kind as people write it: `test-plan` is "test plan", but `mock-up` keeps its hyphen."""
    return kind if kind == "mock-up" else kind.replace("-", " ")
