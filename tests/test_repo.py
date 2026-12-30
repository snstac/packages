"""Offline integration tests. Real package/signature tools, synthetic inputs."""

import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def run(env, *command, fails=None):
    result = subprocess.run(
        command, env=env, capture_output=True, text=True, check=False
    )
    if fails is None:
        assert result.returncode == 0, result.stdout + result.stderr
    else:
        assert result.returncode != 0, result.stdout
        assert fails in result.stderr, result.stderr
    return result.stdout


def fixtures(home, env):
    control = home / "deb/DEBIAN/control"
    control.parent.mkdir(parents=True)
    control.write_text("""Package: example
Version: 1
Architecture: all
Section: misc
Priority: optional
Maintainer: Test <test@example.invalid>
Description: Offline fixture
""")
    run(
        env,
        "dpkg-deb",
        "--root-owner-group",
        "--build",
        home / "deb",
        home / "example.deb",
    )
    spec = home / "example.spec"
    spec.write_text("""Name: example
Version: 1
Release: 1
Summary: Offline fixture
License: MIT
BuildArch: noarch
%description
Offline fixture
%install
mkdir -p %{buildroot}/usr/share/example
echo fixture > %{buildroot}/usr/share/example/test
%files
/usr/share/example/test
""")
    run(env, "rpmbuild", "--define", f"_topdir {home}/build", "-bb", spec)
    shutil.copy(next((home / "build/RPMS").rglob("*.rpm")), home / "example.rpm")


@pytest.fixture(scope="module")
def repo():
    # Keep the agent socket path short and never consult the caller's keyring.
    with tempfile.TemporaryDirectory() as directory:
        home = Path(directory)
        keys = home / "keys"
        keys.mkdir(mode=0o700)
        shutil.copy(ROOT / "tests/gh.sh", home / "gh").chmod(0o755)
        env = {
            "HOME": directory,
            "GNUPGHOME": str(keys),
            "LC_ALL": "C",
            "PATH": f"{home}:{os.environ['PATH']}",
            "GH_TOKEN": "offline",
        }
        fixtures(home, env)
        project = home / "checkout with spaces"
        project.mkdir()
        for name in ("build-repo.sh", "verify_repo.py"):
            shutil.copy(ROOT / name, project)
        (project / "products.txt").write_text("# comment\n\nexample/product")
        try:
            epoch = int(time.time()) - 3600
            run(
                env,
                "gpg",
                "--batch",
                "--faked-system-time",
                str(epoch),
                "--passphrase",
                "",
                "--quick-gen-key",
                "Offline test <test@example.invalid>",
                "rsa2048",
                "sign",
                "0",
            )
            listing = run(env, "gpg", "--with-colons", "--list-secret-keys")
            env["KEYID"] = next(
                row.split(":")[9]
                for row in listing.splitlines()
                if row.startswith("fpr:")
            )
            env["SOURCE_DATE_EPOCH"] = str(epoch + 60)
            run(env, "gpg", "--output", home / "trusted.gpg", "--export", env["KEYID"])
            run(env, project / "build-repo.sh")
            yield project, env
        finally:
            run(env, "gpgconf", "--kill", "gpg-agent")


def verify(repo, site, fails=None):
    project, env = repo
    run(
        env,
        "python3",
        project / "verify_repo.py",
        site,
        project.parent / "trusted.gpg",
        fails=fails,
    )


def test_signed_build(repo):
    project, _ = repo
    verify(repo, project / "site")
    assert not (project.parent / ".rpmmacros").exists()
    assert not list(project.glob(".build.*"))


def test_repeatable(repo):
    project, env = repo
    site = project / "site"

    def snapshot():
        return {
            p.relative_to(site): p.read_bytes() for p in site.rglob("*") if p.is_file()
        }

    before = snapshot()
    run(env, project / "build-repo.sh")
    after = snapshot()
    assert before.keys() == after.keys()
    for path in before:
        assert before[path] == after[path], path


@pytest.mark.parametrize(
    ("pattern", "error"),
    [
        ("apt/**/Release", "Release.gpg"),
        ("apt/**/Release.gpg", "Release.gpg"),
        ("apt/**/InRelease", "InRelease"),
        ("apt/**/Packages", "SHA256 mismatch"),
        ("apt/**/Packages.gz", "SHA256 mismatch"),
        ("apt/**/*.deb", "SHA256 mismatch"),
        ("rpm/repodata/repomd.xml", "repomd.xml.asc"),
        ("rpm/repodata/repomd.xml.asc", "repomd.xml.asc"),
        ("rpm/repodata/*primary.xml.gz", "SHA256 mismatch"),
        ("rpm/*.rpm", "SHA256 mismatch"),
        ("snstac.gpg", "wrong binary key"),
    ],
)
def test_tampering(repo, tmp_path, pattern, error):
    project, _ = repo
    site = shutil.copytree(project / "site", tmp_path / "site")
    target = next(site.glob(pattern))
    data = bytearray(target.read_bytes())
    data[len(data) // 2] ^= 1
    target.write_bytes(data)
    verify(repo, site, fails=error)


def test_symlink(repo, tmp_path):
    project, _ = repo
    site = shutil.copytree(project / "site", tmp_path / "site")
    target = next(site.rglob("*.deb"))
    target.unlink()
    target.symlink_to(project.parent / "example.deb")
    verify(repo, site, fails="unsafe entry")


def test_bad_asset_preserves_site(repo):
    project, env = repo
    run(
        dict(env, DEB_NAME="../outside.deb"),
        project / "build-repo.sh",
        fails="unsafe asset",
    )
    verify(repo, project / "site")
    assert not list(project.glob(".build.*"))


def test_mismatched_signed_release(repo, tmp_path):
    project, env = repo
    site = shutil.copytree(project / "site", tmp_path / "site")
    dist = site / "apt/dists/stable"
    other = tmp_path / "other"
    other.write_bytes((dist / "Release").read_bytes().replace(b"stable", b"testing"))
    run(env, "gpg", "--batch", "--yes", "--clearsign", "-o", dist / "InRelease", other)
    verify(repo, site, fails="InRelease differs")


def test_signed_traversal(repo, tmp_path):
    project, env = repo
    site = shutil.copytree(project / "site", tmp_path / "site")
    xml = site / "rpm/repodata/repomd.xml"
    xml.write_text(xml.read_text().replace('href="repodata/', 'href="../repodata/'))
    run(env, "gpg", "--batch", "--yes", "--armor", "--detach-sign", xml)
    verify(repo, site, fails="unsafe path")


def test_unsigned_rpm_with_signed_metadata(repo, tmp_path):
    project, env = repo
    site = shutil.copytree(project / "site", tmp_path / "site")
    rpm = site / "rpm"
    shutil.copy(project.parent / "example.rpm", next(rpm.glob("*.rpm")))
    shutil.rmtree(rpm / "repodata")
    run(env, "createrepo_c", "--general-compress-type=gz", "--no-database", rpm)
    run(env, "gpg", "--batch", "--armor", "--detach-sign", rpm / "repodata/repomd.xml")
    verify(repo, site, fails="--checksig")
