docker run -d --name s3 -p 8333:8333 -v s3:/data chrislusf/seaweedfs:4.59 server -s3
alias weed-shell="docker exec -i s3 weed shell"

weed-shell <<< "s3.bucket.create -name team-results"
weed-shell <<< "s3.configure -apply -user qaboard -access_key qaboard-key -secret_key qaboard-secret -buckets team-results -actions Read,Write,List"
