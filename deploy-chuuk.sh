#!/bin/bash
set -euo pipefail

# Unified deployment for Chuuk dictionary (main app + Helsinki + Ollama)
# Prerequisites: Azure CLI logged in and permissions on the target subscription.

# Configuration (override with env vars if needed)
RESOURCE_GROUP=${RESOURCE_GROUP:-rg-chuuk-beta-eastus2}
LOCATION=${LOCATION:-eastus2}
CONTAINER_APP_ENV=${CONTAINER_APP_ENV:-chuuk-dictionary-env}
ACR_NAME=${ACR_NAME:-chuukdictregistry}
MAIN_APP_NAME=${MAIN_APP_NAME:-chuuk-dictionary}
MAIN_IMAGE=${MAIN_IMAGE:-chuuk-dictionary-app}
OLLAMA_APP_NAME=${OLLAMA_APP_NAME:-chuuk-ollama}
OLLAMA_IMAGE=${OLLAMA_IMAGE:-chuuk-ollama}
# Ollama is switched off (the site translates with Claude and Google). Set
# DEPLOY_OLLAMA=true to build and run it again; it costs about $47 a month.
DEPLOY_OLLAMA=${DEPLOY_OLLAMA:-false}
IMAGE_TAG=${IMAGE_TAG:-latest}
COSMOS_DB_NAME=${COSMOS_DB_NAME:-chuuk-dictionary-cosmos}
# The MongoDB database inside that account. It has SHARED autoscale throughput:
# every collection draws on one RU/s pool (covered by the account's free tier at
# 1000 RU/s) instead of each collection paying for its own dedicated 400 RU/s.
# A shared-throughput database holds at most 25 collections.
COSMOS_DATABASE=${COSMOS_DATABASE:-chuuk_dictionary_shared}
COSMOS_DATABASE_MAX_RU=${COSMOS_DATABASE_MAX_RU:-1000}
# The original database, whose collections each had dedicated throughput.
COSMOS_LEGACY_DATABASE=${COSMOS_LEGACY_DATABASE:-chuuk_dictionary}
KEY_VAULT_NAME=${KEY_VAULT_NAME:-chuuk-kv-beta}
KV_FLASK_SECRET_NAME=${KV_FLASK_SECRET_NAME:-flask-secret-key}
KV_GOOGLE_API_KEY_NAME=${KV_GOOGLE_API_KEY_NAME:-google-cloud-api-key}
# Optional: the Claude API key for the literal sentences on Article Analysis.
KV_ANTHROPIC_API_KEY_NAME=${KV_ANTHROPIC_API_KEY_NAME:-anthropic-api-key}
# Optional: the Resend API key that emails access code reset links.
KV_RESEND_API_KEY_NAME=${KV_RESEND_API_KEY_NAME:-resend-api-key}
AZURE_SUBSCRIPTION=${AZURE_SUBSCRIPTION:-3aa4f5ef-02e6-469a-9de4-b3b1e4389ca5}
# Storage account for persisting fine-tuned model weights across container restarts.
# The share is mounted at /app/models inside the main container so that any models
# trained or updated at runtime survive redeploys and scale-to-zero events.
MODEL_STORAGE_ACCOUNT=${MODEL_STORAGE_ACCOUNT:-chuukmodelstore}
MODEL_SHARE_NAME=${MODEL_SHARE_NAME:-chuuk-models}
# Mount at a SEPARATE directory so the baked-in /app/models/ in the image is
# never hidden.  Fine-tuned weights are written here and loaded preferentially.
MODEL_MOUNT_PATH=${MODEL_MOUNT_PATH:-/app/model_store}

# Colors
GREEN='\033[0;32m'
BLUE='\033[0;34m'
YELLOW='\033[1;33m'
NC='\033[0m'

log() { printf "${BLUE}%s${NC}\n" "$1"; }
success() { printf "${GREEN}%s${NC}\n" "$1"; }
warn() { printf "${YELLOW}%s${NC}\n" "$1"; }
die() { echo "$1" >&2; exit 1; }

require_az() {
  if ! command -v az >/dev/null 2>&1; then
    echo "Azure CLI not found. Install from https://learn.microsoft.com/cli/azure/install-azure-cli" >&2
    exit 1
  fi
}

ensure_login() {
  log "Checking Azure login..."
  if ! az account show >/dev/null 2>&1; then
    az login
  fi
  log "Setting subscription to ${AZURE_SUBSCRIPTION}..."
  az account set --subscription "$AZURE_SUBSCRIPTION"
  success "Using subscription: $(az account show --query name -o tsv)"
}

ensure_resource_group() {
  log "Ensuring resource group ${RESOURCE_GROUP}..."
  az group create --name "$RESOURCE_GROUP" --location "$LOCATION" >/dev/null
  success "Resource group ready"
}

register_providers() {
  log "Registering providers (Microsoft.App, Microsoft.OperationalInsights)..."
  az provider register --namespace Microsoft.App --wait >/dev/null 2>&1 || true
  az provider register --namespace Microsoft.OperationalInsights --wait >/dev/null 2>&1 || true
}

keyvault_available() {
  if [ -z "$KEY_VAULT_NAME" ]; then
    return 1
  fi
  az keyvault show --name "$KEY_VAULT_NAME" >/dev/null 2>&1
}

ensure_keyvault_and_secrets() {
  if [ -z "$KEY_VAULT_NAME" ]; then
    die "KEY_VAULT_NAME is required. Set KEY_VAULT_NAME to your Azure Key Vault name."
  fi
  log "Checking Key Vault ${KEY_VAULT_NAME} and required secrets..."
  az keyvault show --name "$KEY_VAULT_NAME" >/dev/null || die "Key Vault ${KEY_VAULT_NAME} not found or inaccessible."
  local kv_flask kv_google
  kv_flask=$(fetch_kv_secret "$KV_FLASK_SECRET_NAME")
  [ -n "$kv_flask" ] || die "Secret ${KV_FLASK_SECRET_NAME} not found in vault ${KEY_VAULT_NAME}."
  kv_google=$(fetch_kv_secret "$KV_GOOGLE_API_KEY_NAME")
  [ -n "$kv_google" ] || die "Secret ${KV_GOOGLE_API_KEY_NAME} not found in vault ${KEY_VAULT_NAME}."
  success "Key Vault and secrets available"
}

fetch_kv_secret() {
  local secret_name="$1"
  if keyvault_available; then
    az keyvault secret show --vault-name "$KEY_VAULT_NAME" --name "$secret_name" --query value -o tsv 2>/dev/null || true
  else
    echo ""
  fi
}

ensure_acr() {
  log "Ensuring ACR ${ACR_NAME}..."
  if ! az acr show --name "$ACR_NAME" --resource-group "$RESOURCE_GROUP" >/dev/null 2>&1; then
    az acr create --name "$ACR_NAME" --resource-group "$RESOURCE_GROUP" --location "$LOCATION" --sku Basic --admin-enabled true >/dev/null
    success "ACR created"
  else
    success "ACR exists"
  fi
  ACR_LOGIN_SERVER=$(az acr show --name "$ACR_NAME" --resource-group "$RESOURCE_GROUP" --query loginServer -o tsv)
  ACR_USERNAME=$(az acr credential show --name "$ACR_NAME" --resource-group "$RESOURCE_GROUP" --query username -o tsv)
  ACR_PASSWORD=$(az acr credential show --name "$ACR_NAME" --resource-group "$RESOURCE_GROUP" --query passwords[0].value -o tsv)
}

ensure_env() {
  log "Ensuring Container Apps environment ${CONTAINER_APP_ENV}..."
  if ! az containerapp env show --name "$CONTAINER_APP_ENV" --resource-group "$RESOURCE_GROUP" >/dev/null 2>&1; then
    az containerapp env create --name "$CONTAINER_APP_ENV" --resource-group "$RESOURCE_GROUP" --location "$LOCATION"
    success "Container Apps environment created"
  else
    success "Container Apps environment exists"
  fi
}

ensure_model_storage() {
  # Provision an Azure Storage account + File Share and attach it to the
  # Container Apps environment so that fine-tuned Helsinki model weights
  # survive container restarts, scale-to-zero events, and redeploys.
  #
  # The share is mounted at MODEL_MOUNT_PATH (/app/models) inside the main
  # container; this directory shadows the baked-in models in the image while
  # preserving them as the initial fallback (the storage is populated from the
  # image layer the very first time the container writes there).
  log "Ensuring model storage account ${MODEL_STORAGE_ACCOUNT}..."

  # Storage account names must be globally unique, 3-24 lower-case alphanumeric
  if ! az storage account show --name "$MODEL_STORAGE_ACCOUNT" --resource-group "$RESOURCE_GROUP" >/dev/null 2>&1; then
    az storage account create \
      --name "$MODEL_STORAGE_ACCOUNT" \
      --resource-group "$RESOURCE_GROUP" \
      --location "$LOCATION" \
      --sku Standard_LRS \
      --kind StorageV2 \
      --allow-blob-public-access false \
      --min-tls-version TLS1_2 >/dev/null
    success "Storage account created: ${MODEL_STORAGE_ACCOUNT}"
  else
    success "Storage account exists: ${MODEL_STORAGE_ACCOUNT}"
  fi

  MODEL_STORAGE_KEY=$(az storage account keys list \
    --account-name "$MODEL_STORAGE_ACCOUNT" \
    --resource-group "$RESOURCE_GROUP" \
    --query "[0].value" -o tsv)

  # Create the file share if missing
  if ! az storage share show \
      --name "$MODEL_SHARE_NAME" \
      --account-name "$MODEL_STORAGE_ACCOUNT" \
      --account-key "$MODEL_STORAGE_KEY" >/dev/null 2>&1; then
    az storage share create \
      --name "$MODEL_SHARE_NAME" \
      --account-name "$MODEL_STORAGE_ACCOUNT" \
      --account-key "$MODEL_STORAGE_KEY" \
      --quota 32 >/dev/null   # 32 GiB — plenty for Helsinki Marian weights
    success "File share created: ${MODEL_SHARE_NAME}"
  else
    success "File share exists: ${MODEL_SHARE_NAME}"
  fi

  # Register the storage with the Container Apps environment (idempotent)
  az containerapp env storage set \
    --name "$CONTAINER_APP_ENV" \
    --resource-group "$RESOURCE_GROUP" \
    --storage-name "chuuk-models" \
    --azure-file-account-name "$MODEL_STORAGE_ACCOUNT" \
    --azure-file-account-key "$MODEL_STORAGE_KEY" \
    --azure-file-share-name "$MODEL_SHARE_NAME" \
    --access-mode ReadWrite >/dev/null
  success "Model storage registered with Container Apps environment"
}

build_images() {
  log "Building main image ${MAIN_IMAGE}:${IMAGE_TAG} (linux/amd64)..."
  az acr build --registry "$ACR_NAME" --image "${MAIN_IMAGE}:${IMAGE_TAG}" --file Dockerfile --platform linux/amd64 .
  success "Main image built and pushed"

  if [ "$DEPLOY_OLLAMA" = "true" ]; then
    log "Building Ollama image ${OLLAMA_IMAGE}:${IMAGE_TAG} (linux/amd64)..."
    az acr build --registry "$ACR_NAME" --image "${OLLAMA_IMAGE}:${IMAGE_TAG}" --file Dockerfile.ollama --platform linux/amd64 .
    success "Ollama image built and pushed"
  fi
}

load_or_generate_secret() {
  local key_name="$1"
  local current_value="${!key_name:-}"
  if [ -n "$current_value" ]; then
    printf '%s' "$current_value"
    return
  fi
  local kv_value
  kv_value=$(fetch_kv_secret "$KV_FLASK_SECRET_NAME")
  if [ -n "$kv_value" ]; then
    printf '%s' "$kv_value"
    return
  fi
  if [ -f .env ] && grep -q "^${key_name}=" .env; then
    grep "^${key_name}=" .env | head -1 | cut -d'=' -f2-
    return
  fi
  # Generate once and persist to .env
  local generated
  generated=$(openssl rand -hex 32)
  printf '\n%s=%s\n' "$key_name" "$generated" >> .env
  warn "Generated ${key_name} and saved to .env"
  printf '%s' "$generated"
}

load_optional_env() {
  local key_name="$1"
  local current_value="${!key_name:-}"
  if [ -n "$current_value" ]; then
    printf '%s' "$current_value"
    return
  fi
  if [ -f .env ] && grep -q "^${key_name}=" .env; then
    grep "^${key_name}=" .env | head -1 | cut -d'=' -f2-
  fi
}

load_required_google_key() {
  local kv_value
  kv_value=$(fetch_kv_secret "$KV_GOOGLE_API_KEY_NAME")
  if [ -n "$kv_value" ]; then
    printf '%s' "$kv_value"
    return
  fi
  local from_env
  from_env=$(load_optional_env GOOGLE_CLOUD_API_KEY)
  if [ -n "$from_env" ]; then
    printf '%s' "$from_env"
    return
  fi
  die "GOOGLE_CLOUD_API_KEY not found in Key Vault ${KEY_VAULT_NAME:-<unset>} or environment/.env."
}

fetch_cosmos() {
  log "Fetching Cosmos DB credentials..."
  COSMOS_DB_KEY=$(az cosmosdb keys list --name "$COSMOS_DB_NAME" --resource-group "$RESOURCE_GROUP" --type keys --query primaryMasterKey -o tsv)
  COSMOS_DB_URI="https://${COSMOS_DB_NAME}.documents.azure.com:443/"
  if [ -z "$COSMOS_DB_KEY" ]; then
    echo "Failed to retrieve Cosmos DB key; check permissions and database name." >&2
    exit 1
  fi
  success "Cosmos DB credentials retrieved"
}

# Make sure the app's database exists with shared autoscale throughput, and
# never point the app at an empty database while the legacy one still holds
# the data: that needs scripts/migrate_to_shared_throughput.py first.
ensure_cosmos_database() {
  log "Ensuring Cosmos database ${COSMOS_DATABASE} (shared autoscale, max ${COSMOS_DATABASE_MAX_RU} RU/s)..."
  if ! az cosmosdb mongodb database show --account-name "$COSMOS_DB_NAME" --resource-group "$RESOURCE_GROUP" --name "$COSMOS_DATABASE" >/dev/null 2>&1; then
    az cosmosdb mongodb database create --account-name "$COSMOS_DB_NAME" --resource-group "$RESOURCE_GROUP" \
      --name "$COSMOS_DATABASE" --max-throughput "$COSMOS_DATABASE_MAX_RU" >/dev/null
    success "Created database ${COSMOS_DATABASE}"
  fi
  if ! az cosmosdb mongodb database throughput show --account-name "$COSMOS_DB_NAME" --resource-group "$RESOURCE_GROUP" --name "$COSMOS_DATABASE" >/dev/null 2>&1; then
    die "Database ${COSMOS_DATABASE} has no shared throughput: each collection in it would be billed separately. Use a database created with --max-throughput."
  fi
  local collections legacy
  collections=$(az cosmosdb mongodb collection list --account-name "$COSMOS_DB_NAME" --resource-group "$RESOURCE_GROUP" --database-name "$COSMOS_DATABASE" --query "length(@)" -o tsv)
  if [ "${collections:-0}" = "0" ] && [ "$COSMOS_DATABASE" != "$COSMOS_LEGACY_DATABASE" ] && [ "${ALLOW_EMPTY_DATABASE:-0}" != "1" ]; then
    legacy=$(az cosmosdb mongodb collection list --account-name "$COSMOS_DB_NAME" --resource-group "$RESOURCE_GROUP" --database-name "$COSMOS_LEGACY_DATABASE" --query "length(@)" -o tsv 2>/dev/null || echo 0)
    if [ "${legacy:-0}" != "0" ]; then
      die "Database ${COSMOS_DATABASE} is empty but ${COSMOS_LEGACY_DATABASE} holds ${legacy} collections. Copy the data first: python scripts/migrate_to_shared_throughput.py (or set ALLOW_EMPTY_DATABASE=1 to deploy anyway)."
    fi
  fi
  if [ "${collections:-0}" -ge 24 ]; then
    warn "Database ${COSMOS_DATABASE} has ${collections} collections; a shared-throughput database holds at most 25."
  fi
  success "Cosmos database ready (${collections:-0} collections)"
}

deploy_ollama() {
  log "Deploying Ollama Container App (${OLLAMA_APP_NAME})..."
  local image_ref="${ACR_LOGIN_SERVER}/${OLLAMA_IMAGE}:${IMAGE_TAG}"
  if az containerapp show --name "$OLLAMA_APP_NAME" --resource-group "$RESOURCE_GROUP" >/dev/null 2>&1; then
    # Refresh registry credentials before pulling new image
    az containerapp registry set \
      --name "$OLLAMA_APP_NAME" \
      --resource-group "$RESOURCE_GROUP" \
      --server "$ACR_LOGIN_SERVER" \
      --username "$ACR_USERNAME" \
      --password "$ACR_PASSWORD" >/dev/null

    az containerapp update \
      --name "$OLLAMA_APP_NAME" \
      --resource-group "$RESOURCE_GROUP" \
      --image "$image_ref" \
      --cpu 2.0 \
      --memory 4Gi
    success "Ollama app updated"
  else
    az containerapp create \
      --name "$OLLAMA_APP_NAME" \
      --resource-group "$RESOURCE_GROUP" \
      --environment "$CONTAINER_APP_ENV" \
      --image "$image_ref" \
      --target-port 11434 \
      --ingress internal \
      --cpu 2.0 \
      --memory 4Gi \
      --min-replicas 1 \
      --max-replicas 1 \
      --registry-server "$ACR_LOGIN_SERVER" \
      --registry-username "$ACR_USERNAME" \
      --registry-password "$ACR_PASSWORD"
    success "Ollama app created"
  fi
  OLLAMA_FQDN=$(az containerapp show --name "$OLLAMA_APP_NAME" --resource-group "$RESOURCE_GROUP" --query "properties.configuration.ingress.fqdn" -o tsv)
  OLLAMA_BASE_URL="https://${OLLAMA_FQDN}"
  success "Ollama URL: ${OLLAMA_BASE_URL}"
}

deploy_main() {
  log "Deploying main Container App (${MAIN_APP_NAME})..."
  local image_ref="${ACR_LOGIN_SERVER}/${MAIN_IMAGE}:${IMAGE_TAG}"
  local flask_secret
  flask_secret=$(load_or_generate_secret FLASK_SECRET_KEY)
  local google_key
  google_key=$(load_required_google_key)

  # Build env var list
  ENV_ARGS=(
    "DB_TYPE=cosmos"
    "COSMOS_DB_URI=${COSMOS_DB_URI}"
    "COSMOS_DB_KEY=${COSMOS_DB_KEY}"
    "COSMOS_DATABASE_NAME=${COSMOS_DATABASE}"
    "FLASK_ENV=production"
    "FLASK_DEBUG=0"
    "FLASK_SECRET_KEY=${flask_secret}"
    # Fine-tuned model weights are written here (Azure File Share mount).
    # Baked-in base weights remain in /app/models/ as fallback.
    "MODEL_STORE_PATH=${MODEL_MOUNT_PATH}"
    # No GPU in the container: never auto-retrain there. Models are trained
    # locally and uploaded to the chuuk-models share (see docs/ or memory).
    "TRAINING_SCHEDULER_ENABLED=false"
    # The hosted site has no GPU and runs Helsinki; pages show Google's answer first.
    "PREFERRED_TRANSLATION_ENGINE=google"
  )
  if [ -n "$google_key" ]; then
    ENV_ARGS+=("GOOGLE_CLOUD_API_KEY=${google_key}")
  fi
  if [ -n "${OLLAMA_BASE_URL:-}" ]; then
    ENV_ARGS+=("OLLAMA_BASE_URL=${OLLAMA_BASE_URL}")
  fi
  local anthropic_key
  anthropic_key=$(fetch_kv_secret "$KV_ANTHROPIC_API_KEY_NAME" 2>/dev/null || true)
  if [ -n "$anthropic_key" ]; then
    ENV_ARGS+=("ANTHROPIC_API_KEY=${anthropic_key}")
  else
    warn "No ${KV_ANTHROPIC_API_KEY_NAME} secret in ${KEY_VAULT_NAME}: literal sentences stay off."
  fi
  local resend_key
  resend_key=$(fetch_kv_secret "$KV_RESEND_API_KEY_NAME" 2>/dev/null || true)
  if [ -n "$resend_key" ]; then
    ENV_ARGS+=("RESEND_API_KEY=${resend_key}")
    if [ -n "${RESEND_FROM:-}" ]; then
      ENV_ARGS+=("RESEND_FROM=${RESEND_FROM}")
    fi
  else
    warn "No ${KV_RESEND_API_KEY_NAME} secret in ${KEY_VAULT_NAME}: reset links are shown to the admin, not emailed."
  fi

  if az containerapp show --name "$MAIN_APP_NAME" --resource-group "$RESOURCE_GROUP" >/dev/null 2>&1; then
    # Refresh registry credentials before pulling new image
    az containerapp registry set \
      --name "$MAIN_APP_NAME" \
      --resource-group "$RESOURCE_GROUP" \
      --server "$ACR_LOGIN_SERVER" \
      --username "$ACR_USERNAME" \
      --password "$ACR_PASSWORD" >/dev/null

    az containerapp update \
      --name "$MAIN_APP_NAME" \
      --resource-group "$RESOURCE_GROUP" \
      --image "$image_ref" \
      --set-env-vars "${ENV_ARGS[@]}"

    # Mount the model share and roll a new revision. `az containerapp update`
    # has no --volume/--mount flags, so this goes through a YAML patch. The
    # revision suffix matters too: with an unchanged `:latest` tag and env,
    # Azure treats the update above as a no-op and keeps the old revision
    # running, so the freshly built image would never be pulled.
    local patch_file
    patch_file=$(mktemp -t chuuk-revision).yaml
    az containerapp show --name "$MAIN_APP_NAME" --resource-group "$RESOURCE_GROUP" -o json |
      python3 -c '
import json, sys
mount, suffix = sys.argv[1], sys.argv[2]
template = json.load(sys.stdin)["properties"]["template"]
container = template["containers"][0]
container["volumeMounts"] = [{"volumeName": "models-vol", "mountPath": mount}]
patch = {"properties": {"template": {
    "revisionSuffix": suffix,
    "containers": [container] + template["containers"][1:],
    "scale": template.get("scale"),
    "volumes": [{"name": "models-vol", "storageType": "AzureFile", "storageName": "chuuk-models"}],
}}}
json.dump(patch, sys.stdout)  # JSON is valid YAML
' "$MODEL_MOUNT_PATH" "r$(date +%Y%m%d%H%M%S)" > "$patch_file"
    az containerapp update \
      --name "$MAIN_APP_NAME" \
      --resource-group "$RESOURCE_GROUP" \
      --yaml "$patch_file" >/dev/null
    rm -f "$patch_file"
    success "Main app updated (new revision, model share mounted at ${MODEL_MOUNT_PATH})"
  else
    az containerapp create \
      --name "$MAIN_APP_NAME" \
      --resource-group "$RESOURCE_GROUP" \
      --environment "$CONTAINER_APP_ENV" \
      --image "$image_ref" \
      --registry-server "$ACR_LOGIN_SERVER" \
      --registry-username "$ACR_USERNAME" \
      --registry-password "$ACR_PASSWORD" \
      --target-port 8000 \
      --ingress external \
      --cpu 2.0 \
      --memory 4.0Gi \
      --min-replicas 0 \
      --max-replicas 2 \
      --env-vars "${ENV_ARGS[@]}" \
      --volume "name=models-vol,storage-type=AzureFile,storage-name=chuuk-models" \
      --mount "name=models-vol,mount-path=${MODEL_MOUNT_PATH}"
    success "Main app created"
  fi
  APP_FQDN=$(az containerapp show --name "$MAIN_APP_NAME" --resource-group "$RESOURCE_GROUP" --query "properties.configuration.ingress.fqdn" -o tsv)
  success "Main app URL: https://${APP_FQDN}"
}

# Each build pushes a new image under the same tag and leaves the previous one
# behind untagged (about 4.5 GB each). Remove those so registry storage stays
# inside the 10 GB the Basic plan includes. A failure here never fails the deploy.
cleanup_registry() {
  local repos=("$MAIN_IMAGE")
  if [ "$DEPLOY_OLLAMA" = "true" ]; then
    repos+=("$OLLAMA_IMAGE")
  fi
  local repo digest digests removed
  for repo in "${repos[@]}"; do
    digests=$(az acr manifest list-metadata --registry "$ACR_NAME" --name "$repo" \
      --query "[?tags==null].digest" -o tsv 2>/dev/null || true)
    removed=0
    for digest in $digests; do
      if az acr repository delete --name "$ACR_NAME" --image "${repo}@${digest}" --yes >/dev/null 2>&1; then
        removed=$((removed + 1))
      fi
    done
    log "Registry cleanup: removed ${removed} untagged image(s) from ${repo}"
  done
}

main() {
  log "🚀 Starting Chuuk deployment"
  require_az
  ensure_login
  ensure_resource_group
  ensure_keyvault_and_secrets
  register_providers
  ensure_acr
  ensure_env
  ensure_model_storage
  build_images
  fetch_cosmos
  ensure_cosmos_database
  if [ "$DEPLOY_OLLAMA" = "true" ]; then
    deploy_ollama
  fi
  deploy_main
  cleanup_registry
  echo ""
  success "Deployment complete"
  echo "Main app: https://${APP_FQDN}"
  if [ "$DEPLOY_OLLAMA" = "true" ]; then
    echo "Ollama:   ${OLLAMA_BASE_URL} (internal)"
  fi
  echo "Logs: az containerapp logs show --name ${MAIN_APP_NAME} --resource-group ${RESOURCE_GROUP} --follow"
}

main "$@"
