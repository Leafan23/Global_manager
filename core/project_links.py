import re


# Keep the complete numeric hierarchy, document code, description and extension.
_PROJECT_FILE = re.compile(
    r"^(?:[^.\s]+\.){0,2}?((?:[0-9]{2}\.)*[0-9]{3}(?=[ ._-]).*)$"
)


def project_link_name(name, prefix):
    if not prefix or name.casefold().startswith(prefix.casefold()):
        return name
    match = _PROJECT_FILE.fullmatch(name)
    return prefix + match[1] if match else None
