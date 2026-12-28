# prints the access_key and secret_key of a user that only sees its own buckets
radosgw-admin user create --uid qaboard --display-name QA-Board

# with them, from any machine
export AWS_ACCESS_KEY_ID=... AWS_SECRET_ACCESS_KEY=... AWS_DEFAULT_REGION=us-east-1
aws --endpoint-url http://ceph.kitefin.example:8000 s3 mb s3://team-results
