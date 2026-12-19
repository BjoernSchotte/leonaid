#!/bin/sh
# The CMS steps of the edge stack (specs/edge-argocd), run in the
# campaign-site image by the Jobs tools/deploy/k8s_render.py renders. The
# image-owned operators do the work, as for ./leonaid pilot-cms-provision and
# the CMS phases of ./leonaid upgrade; this script only orders them and is
# safe to repeat on every sync.
#
#   sync     (Sync Job, before the CMS starts) database step 1; a release's
#            EmDash migrations under closed CMS traffic.
#   arm      (PostSync) arm the setup grant for the edge System Admin, whose
#            id the prepare step wrote to /work/admin-id; writes /work/cms-setup
#            (needed or complete) for edge_cms_setup.py.
#   install  (PostSync, after the setup) campaign schema step 4 under closed
#            CMS traffic, then reopen.
#
# Edge data is disposable, so a state the pilot refuses (another EmDash or
# campaign schema inventory) fails the sync: reset edge (application.yaml).
set -eu
mode=${1:-}
provision="node /app/operator/cms-provision-operator.mjs"
migrate="node /app/operator/cms-migration-operator.mjs"
marker=/app/bootstrap-state/cms-maintenance

say() { echo "edge-cms: $*"; }
fail() {
  echo "edge-cms: ERROR: $*" >&2
  exit 1
}
state() { $provision status; }
value() { printf '%s\n' "$2" | sed -n "s/^$1=//p"; }

# Close CMS traffic and give the running CMS time to finish its requests.
# The pilot stops the container before DDL; on edge the marker turns new
# requests away (and /health/ready to 503) and in-flight ones drain.
close() {
  $migrate close
  sleep "${LEONAID_EDGE_CMS_DRAIN_SECONDS:-5}"
}

reopen() {
  if [ -d "$marker" ]; then
    rmdir "$marker"
    say "CMS traffic open again"
  fi
}

case "$mode" in
  sync)
    current=$(state)
    case "$(value storage "$current")" in
      ready) ;;
      *) fail "the media bucket is not ready (storage=$(value storage "$current"))" ;;
    esac
    case "$(value database "$current")" in
      ready) say "1/4 database: ready" ;;
      missing)
        say "1/4 database: provisioning role, database and EmDash migrations"
        $provision database
        ;;
      pending)
        say "EmDash migrations of this release under closed CMS traffic"
        close
        $migrate upgrade-emdash
        ;;
      *) fail "the CMS database is in state $(value database "$current")" ;;
    esac
    current=$(state)
    [ "$(value database "$current")" = ready ] ||
      fail "the CMS database does not verify (database=$(value database "$current"))"
    case "$(value schema "$current")" in
      ready | missing | partial) reopen ;;
      *) fail "the campaign schema is in state $(value schema "$current"); CMS traffic stays as it is" ;;
    esac
    ;;
  arm)
    current=$(state)
    if [ "$(value setup "$current")" = complete ]; then
      case "$(value bootstrap "$current")" in
        consumed | none) $provision complete-setup ;;
      esac
      say "3/4 editor setup: complete"
      echo complete >/work/cms-setup
      exit 0
    fi
    [ -s /work/admin-id ] || fail "the prepare step wrote no System Admin id"
    # A setup that started but never finished leaves a consumed grant; edge
    # withdraws it (allowed only while the CMS holds nothing an editor made).
    if [ "$(value bootstrap "$current")" = consumed ]; then
      $provision reset-setup
    fi
    $provision arm "$(cat /work/admin-id)"
    echo needed >/work/cms-setup
    ;;
  install)
    current=$(state)
    [ "$(value setup "$current")" = complete ] ||
      fail "the editor setup is not complete (setup=$(value setup "$current"))"
    case "$(value bootstrap "$current")" in
      consumed | none) $provision complete-setup ;;
    esac
    case "$(value schema "$current")" in
      ready) say "4/4 campaign schema: ready" ;;
      missing | partial)
        say "4/4 campaign schema: installing under closed CMS traffic"
        close
        $migrate install
        ;;
      *) fail "the campaign schema is in state $(value schema "$current")" ;;
    esac
    current=$(state)
    for expected in database=ready storage=ready schema=ready bootstrap=complete setup=complete; do
      printf '%s\n' "$current" | grep -qx "$expected" ||
        fail "the CMS does not verify (${expected%%=*}=$(value "${expected%%=*}" "$current")); CMS traffic stays closed"
    done
    reopen
    say "OK: the CMS is provisioned"
    ;;
  *)
    echo "usage: edge_cms.sh sync|arm|install" >&2
    exit 64
    ;;
esac
