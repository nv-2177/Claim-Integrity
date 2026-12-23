#!/bin/sh
# First start with PRECEPT_SAMPLE=1 loads the made-up sample tables. Real CMS files go in
# /data/incoming/<folder> and are loaded through the API or: python ingest.py <folder> --store /data/store --activate
set -e
if [ ! -f "$PRECEPT_STORE/precept.db" ] && [ "$PRECEPT_SAMPLE" = "1" ]; then
  python ingest.py --sample --store "$PRECEPT_STORE" --activate
fi
if [ -n "$PRECEPT_ADMIN_USER" ] && [ -n "$PRECEPT_PASSWORD" ]; then
  python auth.py add "$PRECEPT_ADMIN_USER" "${PRECEPT_ADMIN_ROLES:-author,approver,auditor}" --store "$PRECEPT_STORE" || true
fi
exec python -m uvicorn app:create_app --factory --host 0.0.0.0 --port 8000
