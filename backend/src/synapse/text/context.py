"""What a chunk is about, for search only.

A section headed 理由 rarely names the thing it is the reason for: that is in the title. So the
title and the outer headings are indexed together with every chunk. The stored text and its
offsets do not change.
"""


def with_context(title: str, heading_path: str, content: str) -> str:
    headings = [h for h in heading_path.split(" > ") if h]
    if content.startswith("#"):  # the innermost heading is already in the content
        headings = headings[:-1]
    if title and title not in headings and not content.startswith(f"# {title}"):
        headings.insert(0, title)
    return "\n".join([*headings, content])
