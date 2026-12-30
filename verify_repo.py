"""Verify a local, static snstac repository against an independent public key."""

import argparse
import gzip
import hashlib
import subprocess
import xml.etree.ElementTree as ET
from email.parser import BytesParser
from pathlib import Path
from tempfile import TemporaryDirectory


def require(condition, message):
    if not condition:
        raise ValueError(message)


def run(*args):
    return subprocess.check_output(args)


def checked(root, name, size, digest):
    require(
        not Path(name).is_absolute() and ".." not in Path(name).parts,
        f"unsafe path: {name}",
    )
    path = root / name
    require(path.stat().st_size == int(size), f"size mismatch: {path}")
    sha = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            sha.update(block)
    require(sha.hexdigest() == digest, f"SHA256 mismatch: {path}")
    return path


def verify_apt(apt, gpgv):
    dist = apt / "dists/stable"
    release = dist / "Release"
    run(*gpgv, dist / "Release.gpg", release)
    cleartext = run(*gpgv, "--output", "-", dist / "InRelease")
    require(cleartext == release.read_bytes(), "InRelease differs from Release")

    parser = BytesParser()
    hashes = parser.parsebytes(cleartext)["SHA256"]
    require(hashes, "missing Release SHA256")
    files = set()
    for line in hashes.strip().splitlines():
        digest, size, name = line.split()
        files.add(checked(dist, name, size, digest))

    packages = set()
    for arch in ("amd64", "arm64", "armhf"):
        index = dist / f"main/binary-{arch}/Packages"
        compressed = index.with_suffix(".gz")
        require({index, compressed} <= files, f"unlisted Packages index: {arch}")
        data = index.read_bytes()
        require(
            gzip.decompress(compressed.read_bytes()) == data,
            f"Packages.gz differs from Packages: {arch}",
        )
        for stanza in data.strip().split(b"\n\n"):
            if not stanza:
                continue
            record = parser.parsebytes(stanza)
            for field in ("Filename", "Size", "SHA256"):
                require(
                    len(record.get_all(field, [])) == 1, f"invalid {field} in {index}"
                )
            packages.add(
                checked(apt, record["Filename"], record["Size"], record["SHA256"])
            )
    require(packages and packages == set(apt.rglob("*.deb")), "deb inventory mismatch")


def verify_yum(rpm, gpgv, key, tmp):
    repomd = rpm / "repodata/repomd.xml"
    run(*gpgv, repomd.with_suffix(".xml.asc"), repomd)
    metadata = {}
    for entry in ET.parse(repomd).findall("{*}data"):
        kind = entry.attrib["type"]
        require(kind not in metadata, f"duplicate metadata: {kind}")
        checksum = entry.find("{*}checksum")
        require(
            checksum is not None and checksum.get("type") == "sha256",
            f"expected SHA256 for {kind}",
        )
        name = entry.find("{*}location").attrib["href"]
        metadata[kind] = checked(rpm, name, entry.findtext("{*}size"), checksum.text)

    require(
        {"primary", "filelists", "other"} <= metadata.keys(), "missing yum metadata"
    )
    with gzip.open(metadata["primary"]) as stream:
        primary = ET.parse(stream).getroot()
    packages = set()
    for entry in primary.findall("{*}package"):
        checksum = entry.find("{*}checksum")
        require(
            checksum is not None and checksum.get("type") == "sha256",
            "expected SHA256 for RPM",
        )
        name = entry.find("{*}location").attrib["href"]
        size = entry.find("{*}size").attrib["package"]
        packages.add(checked(rpm, name, size, checksum.text))
    require(packages and packages == set(rpm.rglob("*.rpm")), "rpm inventory mismatch")
    # Never import into the user's rpmdb. Require signatures, not just digests.
    rpmkeys = ["rpmkeys", "--dbpath", tmp, "--define", "_pkgverify_level all"]
    run(*rpmkeys, "--import", key)
    run(*rpmkeys, "--checksig", *sorted(packages))


def verify(site, trusted):
    # Check every component before reading any signed or referenced file.
    require(not site.is_symlink() and site.is_dir(), f"unsafe site: {site}")
    for path in site.rglob("*"):
        require(
            not path.is_symlink() and (path.is_file() or path.is_dir()),
            f"unsafe entry: {path}",
        )
    key = site / "snstac.asc"
    public = trusted.read_bytes()
    require(public and (site / "snstac.gpg").read_bytes() == public, "wrong binary key")
    with TemporaryDirectory() as tmp:
        decoded = run("gpg", "--homedir", tmp, "--batch", "--dearmor", "-o", "-", key)
        require(decoded == public, "wrong armored key")
        gpgv = ["gpgv", "--homedir", tmp, "--keyring", trusted.resolve()]
        verify_apt(site / "apt", gpgv)
        verify_yum(site / "rpm", gpgv, key, tmp)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("site", type=Path)
    parser.add_argument("trusted", type=Path, help="trusted binary GPG public keyring")
    args = parser.parse_args()
    try:
        verify(args.site, args.trusted)
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
        ET.ParseError,
        subprocess.CalledProcessError,
    ) as error:
        parser.exit(1, f"verification failed: {error}\n")
    print("Verified apt and yum signatures, metadata and packages")
