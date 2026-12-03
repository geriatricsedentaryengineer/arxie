CATEGORY_LABELS: dict[str, str] = {
    "cs.LG": "Machine Learning",
    "cs.CL": "Language",
    "cs.CV": "Vision",
    "cs.AI": "AI",
    "cs.RO": "Robotics",
    "cs.IR": "Retrieval",
    "cs.NE": "Neural & Evolutionary",
    "stat.ML": "Statistical ML",
    "cs.CR": "Security",
    "cs.HC": "Human-Computer Interaction",
}


def label(code: str) -> str:
    return CATEGORY_LABELS.get(code, code)
