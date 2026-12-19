"""Initialize the banking application with external tracing disabled."""

import os

# Apply before importing application dependencies. Version 1 does not
# permit external tracing, even when inherited environment values enable it.
os.environ["OTEL_SDK_DISABLED"] = "true"
os.environ["LANGSMITH_TRACING"] = "false"
os.environ["LANGCHAIN_TRACING_V2"] = "false"