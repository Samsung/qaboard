docker run -d --name s3 -p 9000:9000 -v s3:/data -e RUSTFS_ACCESS_KEY=admin -e RUSTFS_SECRET_KEY=change-me-too \
  rustfs/rustfs:1.1.0
# its admin API is MinIO's: `mc` works, here the one of Silo's image
alias mcli="docker run --rm -i --network container:s3 -e MC_HOST_local=http://admin:change-me-too@localhost:9000 --entrypoint mcli pgsty/silo:RELEASE.2026-12-26T00-00-00Z"

mcli mb local/team-results
mcli admin user add local qaboard-key qaboard-secret
# policy.json: the policy that QA-Board's form shows
mcli admin policy create local qaboard /dev/stdin < policy.json
mcli admin policy attach local qaboard --user qaboard-key
