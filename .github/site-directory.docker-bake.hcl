# The images built with a site directory outside the repository (ci.yaml's site-directory job): deployments/example/,
# copied to ../qaboard-site/example. Same Dockerfiles and build contexts as website/docs/backend-admin/site-directory.mdx.
# Reads the layers the docker job caches (type=gha); writes no cache of its own.
group "default" {
  targets = ["backend", "website"]
}

target "backend" {
  dockerfile = "backend/Dockerfile"
  target = "production"
  contexts = { site-config = "../qaboard-site/example" }
  args = {
    QABOARD_EXTRA = "example"
    # a stand-in for SIRC's cde, written by the job
    CDE_PACKAGE = "cde @ file:///qaboard/site-config/fake-cde"
  }
  tags = ["qaboard-site-example:backend"]
  cache-from = ["type=gha,scope=backend"]
}

target "website" {
  dockerfile = "website/Dockerfile"
  target = "build"
  contexts = { site-config = "../qaboard-site/example" }
  args = { QABOARD_SITE = "example" }
  tags = ["qaboard-site-example:website"]
  cache-from = ["type=gha,scope=website"]
}
