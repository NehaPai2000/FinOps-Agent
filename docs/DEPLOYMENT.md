# Deployment notes

## Local auth

The app uses `DefaultAzureCredential`, so local dev can use:

```bash
az login
az account set --subscription "<subscription>"
```

## Service principal auth

Set:

```bash
AZURE_TENANT_ID=
AZURE_CLIENT_ID=
AZURE_CLIENT_SECRET=
```

## Managed identity auth

When deployed to Azure Container Apps, App Service, or AKS workload identity, assign the identity:

- Reader
- Cost Management Reader
- Advisor Reader

## Docker Compose

```bash
docker compose up --build
```

UI: http://localhost:8501  
API: http://localhost:8000/docs
