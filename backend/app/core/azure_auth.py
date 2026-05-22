from azure.identity import DefaultAzureCredential


def get_credential() -> DefaultAzureCredential:
    """Uses Azure CLI locally, managed identity in Azure, or service principal env vars in CI."""
    return DefaultAzureCredential(exclude_interactive_browser_credential=False)
