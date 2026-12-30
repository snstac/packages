#!/bin/bash
# Build and verify apt + yum repositories before replacing site/.
set -euo pipefail
export LC_ALL=C TZ=UTC
shopt -s nullglob
cd -P -- "$(dirname -- "$0")"

die() { echo "build: $*" >&2; exit 1; }
: "${KEYID:?set KEYID to the GPG signing key fingerprint or long ID}"
: "${GH_TOKEN:?set GH_TOKEN to a read-only product release token}"
BASE_URL="${BASE_URL:-https://snstac.github.io/packages}"
[[ $BASE_URL =~ ^https://[a-zA-Z0-9._:/-]+$ ]] || die "invalid BASE_URL"
[[ $KEYID =~ ^([[:xdigit:]]{16}|[[:xdigit:]]{40}|[[:xdigit:]]{64})$ ]] || die "invalid KEYID"
fingerprint=$(gpg --batch --with-colons --list-secret-keys "$KEYID" |
    awk -F: '$1 == "sec" {primary=1} primary && $1 == "fpr" {print $10; primary=0}')
[[ $fingerprint =~ ^[[:xdigit:]]{40,64}$ ]] || die "expected one signing key"

epoch=${SOURCE_DATE_EPOCH:-$(date +%s)}
[[ $epoch =~ ^[0-9]+$ ]] || die "invalid SOURCE_DATE_EPOCH"
release_date=$(date -u -d "@$epoch" '+%a, %d %b %Y %T +0000')
sign=(gpg --batch --local-user "$fingerprint" --digest-algo SHA256)
rpm_args="--batch"
if [[ -n ${SOURCE_DATE_EPOCH:-} ]]; then
    sign+=(--faked-system-time "${epoch}!")
    rpm_args+=" --faked-system-time ${epoch}!"
fi

[[ -f products.txt && ! -L products.txt ]] || die "expected regular products.txt"
[[ ! -L site && ( ! -e site || -d site ) ]] || die "unsafe site destination"
stage=$(mktemp -d "$PWD/.build.XXXXXXXX")
cleanup() {
    # Never delete the last good build if installing its replacement failed.
    if [[ -d $stage/previous && ! -d $stage/../site ]]; then
        mv -T -- "$stage/previous" "$stage/../site" || return 1
    fi
    rm -rf -- "$stage"
}
trap cleanup EXIT
cd "$stage"
mkdir work site
echo "==> Downloading latest release assets"
while read -r repo || [[ -n $repo ]]; do
    [[ -z $repo || $repo == "#"* ]] && continue
    [[ $repo =~ ^[a-zA-Z0-9-]+/[a-zA-Z0-9_.-]+$ && $repo != */. && $repo != */.. ]] ||
        die "invalid product: $repo"
    echo "  - $repo"
    # Fetch by numeric ID; validate each remote name before opening a file.
    gh api "repos/$repo/releases/latest" --jq '.assets[] | [.id, .name] | @tsv' > assets
    found=0
    while IFS=$'\t' read -r id name; do
        case $name in
            *latest*|*.src.rpm) continue ;;
            *.deb|*.rpm) ;;
            *) continue ;;
        esac
        [[ $id =~ ^[0-9]+$ && $name =~ ^[a-zA-Z0-9][a-zA-Z0-9_.+~-]*$ ]] ||
            die "unsafe asset name or ID"
        [[ ! -e work/$name && ! -L work/$name ]] || die "duplicate asset: $name"
        gh api "repos/$repo/releases/assets/$id" -H 'Accept: application/octet-stream' > "work/$name"
        found=1
    done < assets
    (( found )) || die "no versioned packages for $repo"
done < ../products.txt
debs=(work/*.deb)
rpms=(work/*.rpm)
(( ${#debs[@]} && ${#rpms[@]} )) || die "need both deb and rpm packages"

# Keep this public iconset pinned to the version used by cockpit-aiscot.
ICONSET_VERSION=v7.3.0
mkdir site/iconset
icon="site/iconset/ais-ships-iconset-$ICONSET_VERSION.zip"
gh api "repos/snstac/aiscot/contents/src/aiscot/data/ais-ships-iconset.zip?ref=$ICONSET_VERSION" \
    -H 'Accept: application/vnd.github.raw+json' > "$icon"
sha256sum "$icon"
unset GH_TOKEN

echo "==> Building apt repository"
mkdir -p site/apt/conf
cat > site/apt/conf/distributions <<EOF
Origin: snstac
Label: snstac
Codename: stable
Suite: stable
Architectures: amd64 arm64 armhf
Components: main
Description: Sensors & Signals LLC package repository
EOF
reprepro -b site/apt includedeb stable "${debs[@]}"
PKG_LIST=$(reprepro -b site/apt list stable | awk '{print "<li><code>" $2 " " $3 "</code></li>"}' | sort -u)
rm -rf site/apt/{db,conf}
# reprepro uses the wall clock. Normalize Date before signing both forms.
dist=site/apt/dists/stable
sed -i "s/^Date:.*/Date: $release_date/" "$dist/Release"
"${sign[@]}" --armor --detach-sign -o "$dist/Release.gpg" "$dist/Release"
"${sign[@]}" --clearsign -o "$dist/InRelease" "$dist/Release"

echo "==> Building yum repository"
mkdir site/rpm
mv -- "${rpms[@]}" site/rpm/
rpmsign --define "_gpg_name $fingerprint" --define "_gpg_sign_cmd_extra_args $rpm_args" \
    --define "__gpg /usr/bin/gpg" --addsign site/rpm/*.rpm
touch -d "@$epoch" site/rpm/*.rpm
createrepo_c --workers 1 --no-database --checksum sha256 --general-compress-type=gz \
    --revision "$epoch" --set-timestamp-to-revision --error-exit-val site/rpm
"${sign[@]}" --detach-sign --armor site/rpm/repodata/repomd.xml

echo "==> Writing keys and client config"
gpg --batch --export "$fingerprint" > trusted.gpg
test -s trusted.gpg
cp trusted.gpg site/snstac.gpg
gpg --batch --armor --export "$fingerprint" > site/snstac.asc

cat > site/snstac.sources <<EOF
Types: deb
URIs: ${BASE_URL}/apt
Suites: stable
Components: main
Signed-By: /usr/share/keyrings/snstac.gpg
EOF

cat > site/snstac.repo <<EOF
[snstac]
name=Sensors & Signals LLC
baseurl=${BASE_URL}/rpm
enabled=1
gpgcheck=1
repo_gpgcheck=1
gpgkey=${BASE_URL}/snstac.asc
EOF

# Pages: no Jekyll processing
touch site/.nojekyll

#
# index page
#
cat > site/index.html <<EOF
<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Sensors &amp; Signals LLC Package Repository</title>
<style>
body { font-family: system-ui, sans-serif; max-width: 46rem; margin: 2rem auto; padding: 0 1rem; color: #222; }
pre { background: #f4f4f4; padding: .8rem; overflow-x: auto; border-radius: 4px; }
code { background: #f4f4f4; padding: 0 .2rem; }
</style>
</head>
<body>
<h1>Sensors &amp; Signals LLC Package Repository</h1>
<p>Signed apt and yum/dnf repositories for <a href="https://github.com/snstac">snstac</a> TAK gateway packages.
Rebuilt automatically from the latest GitHub Releases.</p>

<h2>Debian / Ubuntu / Raspberry Pi OS</h2>
<pre>sudo curl -fsSL -o /usr/share/keyrings/snstac.gpg ${BASE_URL}/snstac.gpg
sudo curl -fsSL -o /etc/apt/sources.list.d/snstac.sources ${BASE_URL}/snstac.sources
sudo apt update
sudo apt install lincot cockpit-lincot</pre>

<h2>Red Hat / Fedora / CentOS Stream / Rocky / Alma</h2>
<pre>sudo curl -fsSL -o /etc/yum.repos.d/snstac.repo ${BASE_URL}/snstac.repo
sudo dnf install lincot cockpit-lincot</pre>

<h2>Packages</h2>
<ul>
${PKG_LIST}
</ul>

<p>Signing key fingerprint: <code>${fingerprint}</code><br>
Source: <a href="https://github.com/snstac/packages">snstac/packages</a></p>
</body>
</html>
EOF

python3 ../verify_repo.py site trusted.gpg
cd ..
if [[ -d site ]]; then
    mv -T -- site "$stage/previous"
fi
mv -T -- "$stage/site" site
echo "==> Done; site/ ready to deploy"
du -sh site
