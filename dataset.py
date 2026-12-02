"""Load an equation dataset written as 'field: value' blocks (see dataset_dev.txt)."""

REQUIRED = ("id", "latex", "construct", "difficulty", "expect")


def load_dataset(path):
    blocks, current = [], {}
    with open(path, encoding="utf-8") as f:
        for number, line in enumerate(list(f) + [""], start=1):
            line = line.rstrip("\n")
            if line.startswith("#"):
                continue
            if not line.strip():
                if current:
                    blocks.append(current)
                    current = {}
                continue
            field, separator, value = line.partition(":")
            if not separator:
                raise ValueError(f"{path} line {number}: expected 'field: value'")
            current[field.strip()] = value.strip()

    seen = set()
    for block in blocks:
        missing = [name for name in REQUIRED if not block.get(name)]
        if missing:
            raise ValueError(f"{block.get('id', '?')}: missing {missing}")
        if block["id"] in seen:
            raise ValueError(f"duplicate id {block['id']}")
        seen.add(block["id"])
        block["functions"] = block.get("functions", "").split()
        block["variables"] = block.get("variables", "").split()
    return blocks
