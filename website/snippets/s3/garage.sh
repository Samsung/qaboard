docker run -d --name s3 -p 3900:3900 -v s3:/data -v ./garage.toml:/etc/garage.toml:ro \
  dxflrs/garage:v2.6.0 /garage server --single-node
alias garage="docker exec s3 /garage"

garage bucket create team-results
garage key create qaboard    # prints the key ID and the secret key
garage bucket allow team-results --read --write --key qaboard
