docker run -d --name s3 -p 9000:9000 -v s3:/data -e MINIO_ROOT_USER=admin -e MINIO_ROOT_PASSWORD=change-me-too \
  pgsty/silo:RELEASE.2026-12-26T00-00-00Z server /data
alias mcli="docker exec -i s3 mcli"    # its client; `mc` on your machine works too

mcli alias set local http://localhost:9000 admin change-me-too
mcli mb local/team-results
mcli admin user add local qaboard-key qaboard-secret
# policy.json: the policy that QA-Board's form shows
mcli admin policy create local qaboard /dev/stdin < policy.json
mcli admin policy attach local qaboard --user qaboard-key
