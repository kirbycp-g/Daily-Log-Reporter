# Terraform Infrastructure as Code (`infra/terraform/`)

Provisions the GitHub Actions deployment environment, strategic model-routing variables, optional Human-in-the-Loop (HITL) Pages approval reviewers, and optional Google Cloud Run + Secret Manager + Cloud Trace observability resources.

## Usage

```bash
cd infra/terraform
cp terraform.tfvars.example terraform.tfvars
# Edit terraform.tfvars (never store secrets inside tfvars!)

export GITHUB_TOKEN="your-github-admin-token"
export TF_VAR_gemini_api_key="your-gemini-api-key"
export TF_VAR_report_passphrase="your-aes-256-passphrase"

terraform init
terraform plan
terraform apply
```

## Validation (CI)

CI validates formatting and configuration syntax on every push and pull request:

```bash
terraform fmt -check -recursive
terraform init -backend=false
terraform validate
```
