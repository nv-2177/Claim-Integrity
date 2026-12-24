#!/bin/sh
# First start with PRECEPT_SAMPLE=1 loads the made-up sample tables and leaves made-up 2027Q2 to 2027Q4 in
# the incoming area, ready to be loaded while claims run. Real CMS files go in $PRECEPT_INCOMING/<folder> and
# are loaded through the API or: python ingest.py <folder> --store $PRECEPT_STORE --activate
# The platform may choose the port (PORT); 8000 otherwise.
set -e
PYTHON=python3                # macOS has only this name
command -v python3 >/dev/null 2>&1 || PYTHON=python
if [ "${#PRECEPT_API_KEY}" -lt 16 ]; then
  echo "PRECEPT_API_KEY must be set to a key of at least 16 characters (the claim feed needs it)" >&2
  exit 1
fi
if [ ! -f "$PRECEPT_STORE/precept.db" ] && [ "$PRECEPT_SAMPLE" = "1" ]; then
  "$PYTHON" ingest.py --sample --store "$PRECEPT_STORE" --activate
  for quarter in 2027Q2 2027Q3 2027Q4; do "$PYTHON" ingest.py --next-quarter "$PRECEPT_INCOMING/$quarter"; done
fi
if [ -n "$PRECEPT_ADMIN_USER" ] && [ -n "$PRECEPT_PASSWORD" ]; then
  "$PYTHON" auth.py add "$PRECEPT_ADMIN_USER" "${PRECEPT_ADMIN_ROLES:-author,approver,auditor}" --store "$PRECEPT_STORE" || true
fi
# nobody can approve a rule they wrote, so a one-user service could never activate one
if [ -n "$PRECEPT_APPROVER_USER" ] && [ -n "$PRECEPT_APPROVER_PASSWORD" ]; then
  PRECEPT_PASSWORD="$PRECEPT_APPROVER_PASSWORD" "$PYTHON" auth.py add "$PRECEPT_APPROVER_USER" approver,auditor --store "$PRECEPT_STORE" || true
fi
exec "$PYTHON" -m uvicorn app:create_app --factory --host 0.0.0.0 --port "${PORT:-8000}"
