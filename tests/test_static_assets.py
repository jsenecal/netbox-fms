"""Guards on the front-end assets the plugin ships.

The plugin must work on a NetBox with no route to the internet, so every
script and stylesheet a template pulls in has to come from the package's own
static files.
"""

import json
import re
import tomllib
from pathlib import Path

import netbox_fms

PACKAGE_ROOT = Path(netbox_fms.__file__).parent
TEMPLATES_ROOT = PACKAGE_ROOT / "templates"
STATIC_ROOT = PACKAGE_ROOT / "static" / "netbox_fms"
VENDORED_D3 = STATIC_ROOT / "vendor" / "d3"

# A <script src> or <link href> whose URL is absolute or protocol-relative.
EXTERNAL_ASSET = re.compile(
    r"""<(?:script|link)\b[^>]*?\b(?:src|href)\s*=\s*["']?\s*(?:https?:)?//""",
    re.IGNORECASE | re.DOTALL,
)
STATIC_TAG = re.compile(r"""{%\s*static\s+["']([^"']+)["']\s*%}""")
D3_BANNER_VERSION = re.compile(r"^// https://d3js\.org v(\S+) ")


def test_templates_load_no_external_scripts_or_styles():
    """Regression test for #238: D3 was loaded from a public CDN."""
    offenders = sorted(
        str(template.relative_to(TEMPLATES_ROOT))
        for template in TEMPLATES_ROOT.rglob("*.html")
        if EXTERNAL_ASSET.search(template.read_text(encoding="utf-8"))
    )
    assert offenders == []


def test_vendored_d3_matches_pinned_version():
    """The committed D3 copy is the version package.json pins, with its notices.

    Fails when the pin is bumped without ``npm run build`` refreshing the
    vendored file.
    """
    package = json.loads((STATIC_ROOT / "package.json").read_text(encoding="utf-8"))
    pinned = package["devDependencies"]["d3"]

    with (VENDORED_D3 / "d3.min.js").open(encoding="utf-8") as bundle:
        banner = D3_BANNER_VERSION.match(bundle.readline())

    assert banner is not None
    assert banner.group(1) == pinned
    assert (VENDORED_D3 / "LICENSE").is_file()


def test_static_files_used_by_templates_are_packaged():
    """Every ``{% static %}`` file exists and matches a package-data glob.

    A file outside the globs works from a source checkout and then 404s once
    the plugin is installed from a wheel.
    """
    pyproject = tomllib.loads((PACKAGE_ROOT.parent / "pyproject.toml").read_text(encoding="utf-8"))
    packaged = {
        path.relative_to(PACKAGE_ROOT / "static").as_posix()
        for pattern in pyproject["tool"]["setuptools"]["package-data"]["netbox_fms"]
        if pattern.startswith("static/")
        for path in PACKAGE_ROOT.glob(pattern)
    }
    referenced = {
        name
        for template in TEMPLATES_ROOT.rglob("*.html")
        for name in STATIC_TAG.findall(template.read_text(encoding="utf-8"))
        if name.startswith("netbox_fms/")
    }

    assert referenced
    assert referenced - packaged == set()
