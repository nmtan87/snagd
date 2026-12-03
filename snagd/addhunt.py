"""Interactive 'add a hunt' flow — appends a hunt block to config.yaml.

Kept as plain-text append (not a YAML re-dump) so the helpful comments in
config.yaml survive. Assumes 'hunts:' is the last top-level key in the file,
which is how config.example.yaml ships.
"""

from __future__ import annotations

from pathlib import Path

from .synonyms import expand_queries


def _csv(prompt: str) -> list:
    raw = input(prompt).strip()
    return [x.strip() for x in raw.split(",") if x.strip()] if raw else []


def _yaml_list(items: list) -> str:
    return "[" + ", ".join(f'"{i}"' for i in items) + "]"


def add_hunt_interactive(config_path: str = "config.yaml") -> int:
    p = Path(config_path)
    if not p.exists():
        print(f"{config_path} not found. Copy config.example.yaml to config.yaml first.")
        return 1

    print("\nAdd a hunt (press Enter to skip optional fields).\n")
    name = input("Name (e.g. 'Patagonia navy gilet — M'): ").strip()
    query = input("Search text (e.g. 'patagonia gilet'): ").strip()
    if not name or not query:
        print("Name and search text are required. Aborted.")
        return 1

    sizes = _csv("Sizes, comma-separated (e.g. M, Medium) [optional]: ")
    colors = _csv("Colours to flag (e.g. navy, blue) [optional]: ")
    exclude = _csv("Exclude words (e.g. kids, dog) [optional]: ")
    max_price = input("Max price [optional]: ").strip()
    sources = _csv("Sources [default ebay, vinted, depop]: ") or ["ebay", "vinted", "depop"]

    # Show what synonym expansion will actually search for.
    terms = expand_queries([query])
    print(f"\nThis will search for: {', '.join(terms)}")

    lines = [f'  - name: "{name}"', f'    query: "{query}"']
    if sizes:
        lines.append(f"    sizes: {_yaml_list(sizes)}")
    if colors:
        lines.append(f"    colors: {_yaml_list(colors)}")
    if exclude:
        lines.append(f"    exclude: {_yaml_list(exclude)}")
    if max_price:
        lines.append(f"    max_price: {max_price}")
    lines.append(f"    sources: {_yaml_list(sources)}")
    block = "\n".join(lines) + "\n"

    text = p.read_text(encoding="utf-8")
    if not text.endswith("\n"):
        text += "\n"
    p.write_text(text + block, encoding="utf-8")
    print(f"\n✅ Added '{name}' to {config_path}.")
    print("Restart the engine (or it'll be picked up on the next run) to start watching it.")
    return 0
