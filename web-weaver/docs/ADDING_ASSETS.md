# Adding Web Sites & Company Repositories

## Registering a Tracked Company Repository

Use `web-weaver assets register` to add a product, library, or service repository to `registry/assets.json`:

```sh
web-weaver assets register \
  --id my-product \
  --name "My Product" \
  --type product-platform \
  --role core-service \
  --repo https://github.com/savagenights/my-product.git \
  --branch main \
  --credentials GITHUB_TOKEN
```

## Registering a Deployable Web Site (Git → Cloud Run → Cloudflare)

Include `--domain` (and optionally `--service`, `--region`, `--worker`, `--local-path`):

```sh
web-weaver assets register \
  --id tanukura-web \
  --name "Tanukura Website" \
  --type web-site \
  --role company-site \
  --repo https://github.com/savagenights/tanukura-web.git \
  --local-path F:/tanukura-web \
  --domain tanukura.com \
  --hosts tanukura.com www.tanukura.com \
  --service tanukura-web \
  --region us-central1 \
  --worker tanukura-web \
  --status active
```

## Bootstrapping a New Static Container Site

Copy the standardized templates into the new site repository:

- `templates/Dockerfile.static` → `Dockerfile`
- `templates/nginx.default.conf.template` → `nginx/default.conf.template`
- `templates/cloudflare-worker.js` → `cloudflare/worker.js` (optional; `web-weaver` falls back to its built-in template automatically)
- `templates/github-actions-cloudrun-cloudflare.yml` → `.github/workflows/deploy.yml` (optional CI automation)

Then verify and deploy:

```sh
web-weaver keys check --site tanukura-web
web-weaver pipeline plan tanukura-web
web-weaver pipeline deploy tanukura-web --dry-run
web-weaver pipeline deploy tanukura-web --prompt-missing-keys
```
