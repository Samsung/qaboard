docker run -d --name s3 -p 7070:7070 -v /mnt/results:/data -v s3-iam:/iam -e ROOT_ACCESS_KEY=admin -e ROOT_SECRET_KEY=change-me-too \
  versity/versitygw:v1.12.0 --iam-dir /iam posix /data
alias versitygw="docker exec s3 versitygw admin --endpoint-url http://localhost:7070 --access admin --secret change-me-too"

versitygw create-user --access qaboard-key --secret qaboard-secret --role user
versitygw create-bucket --owner qaboard-key --bucket team-results
