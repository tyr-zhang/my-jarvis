"""连接器体系：以 MCP server 形式接入外部系统（凭据与登录态的落脚处）。"""
from .registry import (
                       ConnectorDef,
                       create_connector,
                       delete_connector,
                       delete_credential,
                       get_connector,
                       load_connectors,
                       read_credential,
                       set_connector_status,
                       update_connector,
                       validate_connector,
                       write_connector,
                       write_credential,
)

__all__ = ["ConnectorDef", "create_connector", "delete_connector", "delete_credential",
           "get_connector", "load_connectors", "read_credential",
           "set_connector_status", "update_connector", "validate_connector",
           "write_credential", "write_connector"]
