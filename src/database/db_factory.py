"""
Database abstraction layer for Azure Cosmos DB with MongoDB API.
Supports both connection string and managed identity authentication.
"""

import os
from pathlib import Path
from dotenv import load_dotenv
from urllib.parse import urlparse

import src.database.entry_rows  # noqa: F401  (its listener must be registered before a client is made)

# Load environment variables from .env file if it exists (local development)
# In production (Azure), environment variables are set directly
project_root = Path(__file__).parent.parent.parent
env_path = project_root / ".env"
if env_path.exists():
    load_dotenv(env_path, override=True)
    print(f"📁 Loaded .env file from: {env_path}")
else:
    print("☁️ Using environment variables from Azure (no .env file)")


def get_database_client():
    """Get Cosmos DB client using MongoDB API"""
    return get_cosmos_client()


def _get_client_with_managed_identity(account_name: str):
    """Get Cosmos DB client using Azure Managed Identity.

    This is the most secure authentication method for Azure resources.
    The managed identity must have appropriate RBAC permissions on Cosmos DB.
    """
    try:
        from pymongo import MongoClient
        from azure.identity import DefaultAzureCredential

        print("🔐 Using Managed Identity for Cosmos DB authentication")

        # Get access token using managed identity
        credential = DefaultAzureCredential()
        # Cosmos DB MongoDB API uses the Cosmos DB resource scope
        token = credential.get_token("https://cosmos.azure.com/.default")

        # Build connection string with token
        # For Cosmos DB MongoDB API with AAD auth
        connection_string = (
            f"mongodb://{account_name}:{token.token}@{account_name}.mongo.cosmos.azure.com:10255/"
            f"?ssl=true&replicaSet=globaldb&maxIdleTimeMS=120000&appName=@{account_name}@&retryWrites=false"
            f"&authMechanism=MONGODB-AWS"
        )

        print(f"✅ Connecting to Azure Cosmos DB with Managed Identity: {account_name}.mongo.cosmos.azure.com")
        return MongoClient(connection_string, serverSelectionTimeoutMS=30000)

    except ImportError:
        print("⚠️ azure-identity package required for managed identity. Install with: pip install azure-identity")
        raise
    except Exception as e:
        print(f"❌ Managed Identity authentication failed: {e}")
        raise


def get_cosmos_client():
    """Get Cosmos DB client using MongoDB API.

    Authentication order:
    1. Direct MongoDB connection string (COSMOS_MONGO_CONNECTION_STRING)
    2. Managed Identity (if USE_MANAGED_IDENTITY=true)
    3. Connection string with key (COSMOS_DB_URI + COSMOS_DB_KEY)
    4. Fallback to local MongoDB
    """
    try:
        from pymongo import MongoClient
        import urllib.parse

        # Check for direct MongoDB connection string first
        mongo_connection_string = os.getenv("COSMOS_MONGO_CONNECTION_STRING")
        if mongo_connection_string:
            print("✅ Using direct MongoDB connection string")
            return MongoClient(mongo_connection_string, serverSelectionTimeoutMS=30000)

        # Check if managed identity is enabled
        use_managed_identity = os.getenv("USE_MANAGED_IDENTITY", "false").lower() == "true"
        endpoint = os.getenv("COSMOS_DB_URI", "https://localhost:8081")
        key = os.getenv("COSMOS_DB_KEY")

        parsed_endpoint = urlparse(endpoint)
        endpoint_host = parsed_endpoint.netloc or parsed_endpoint.path

        account_name = os.getenv("COSMOS_ACCOUNT_NAME")
        if not account_name and endpoint_host.endswith(".documents.azure.com:443"):
            account_name = endpoint_host.removesuffix(".documents.azure.com:443")
        elif not account_name and endpoint_host.endswith(".documents.azure.com"):
            account_name = endpoint_host.removesuffix(".documents.azure.com")
        elif not account_name and endpoint_host.endswith(".mongo.cosmos.azure.com:10255"):
            account_name = endpoint_host.removesuffix(".mongo.cosmos.azure.com:10255")
        elif not account_name and endpoint_host.endswith(".mongo.cosmos.azure.com"):
            account_name = endpoint_host.removesuffix(".mongo.cosmos.azure.com")
        elif not account_name:
            account_name = "chuuk-dictionary-cosmos"

        if use_managed_identity:
            return _get_client_with_managed_identity(account_name)

        print("🔍 DB Connection Debug:")
        print(f"  - endpoint: {endpoint}")
        print(f"  - account_name: {account_name}")
        print(f"  - key exists: {bool(key)}")
        print(f"  - endpoint host: {endpoint_host}")
        print(f"  - 'documents.azure.com' in endpoint: {'documents.azure.com' in endpoint_host}")
        print(f"  - 'cosmos.azure.com' in endpoint: {'cosmos.azure.com' in endpoint_host}")

        if key and (
            "documents.azure.com" in endpoint_host or "cosmos.azure.com" in endpoint_host
        ):
            # Azure Cosmos DB MongoDB connection string
            # URL-encode the key to handle special characters
            encoded_key = urllib.parse.quote_plus(key)
            connection_string = f"mongodb://{account_name}:{encoded_key}@{account_name}.mongo.cosmos.azure.com:10255/?ssl=true&replicaSet=globaldb&maxIdleTimeMS=120000&appName=@{account_name}@&retryWrites=false"
            print(f"✅ Connecting to Azure Cosmos DB: {account_name}.mongo.cosmos.azure.com")
            return MongoClient(connection_string, serverSelectionTimeoutMS=30000)
        else:
            # Fallback to local MongoDB
            print("❌ Connecting to local MongoDB (Cosmos DB credentials not found)")
            return MongoClient("mongodb://localhost:27017/", serverSelectionTimeoutMS=5000)

    except ImportError:
        raise ImportError("pymongo package required for MongoDB API. Install with: pip install pymongo")


DEFAULT_DATABASE_NAME = "chuuk_dictionary"


def get_database_name() -> str:
    """The database every collection lives in. ``COSMOS_DATABASE_NAME`` picks
    it (the deploy script sets it to the shared-throughput database, where all
    collections draw on one RU/s pool instead of each paying for its own)."""
    return os.getenv("COSMOS_DATABASE_NAME", "").strip() or DEFAULT_DATABASE_NAME


def get_database_config():
    """Get Cosmos DB configuration"""
    return {
        "type": "cosmos",
        "database_name": get_database_name(),
        "container_name": "dictionary_entries",
        "pages_container": "dictionary_pages",
        "words_container": "words",
        "phrases_container": "phrases",
        "paragraphs_container": "paragraphs",
        "users_container": "users",
    }
