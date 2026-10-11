from __future__ import annotations

from mcp.server.mcpserver import MCPServer


def create_mcp() -> MCPServer:
    server = MCPServer("rpg-table", instructions="Service rpg-table de la plateforme JDR.")

    @server.tool(description="Vérifier que le service rpg-table répond et connaître sa version.")
    def service_info() -> dict:
        return {"service": "rpg-table", "version": "0.1.0"}

    return server
