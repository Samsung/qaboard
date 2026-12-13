# The demo-data image (ghcr.io/<owner>/qaboard:demo-data): the docs' demo projects, restored into a QA-Board server
# by restore.sh, the first time it starts. Built by `docs-media/snapshot.py image` from a snapshot of the demo stack,
# which writes db.sql, results.tar, metadata.json, demo-data.txt and mtimes.txt next to this file (docs-media/README.md).
# On the PostgreSQL of the demo stack that dumped db.sql (docs-media/compose.demo.yml): 16, the oldest it's restored
# into (the Helm chart's; the compose quickstart runs 19). psql 16 restores into newer servers too.
FROM postgres:16-alpine
# The data first: a new script alone doesn't change the big layer
COPY metadata.json demo-data.txt mtimes.txt db.sql results.tar /demo/
COPY restore.sh shift-dates.sql showcases.json /demo/
ENTRYPOINT ["/demo/restore.sh"]
CMD []
