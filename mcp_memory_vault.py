#!/usr/bin/env python3
"""
Simple MCP Memory Vault Server
"""

import json
import sys
import asyncio
from simple_memory_vault import MemoryVault

class SimpleMCPServer:
    def __init__(self):
        self.vault = MemoryVault()
    
    async def handle_request(self, request):
        try:
            if request.get("method") == "tools/list":
                return {
                    "tools": [
                        {
                            "name": "store_conversation",
                            "description": "Store a conversation in memory vault",
                            "inputSchema": {
                                "type": "object",
                                "properties": {
                                    "content": {"type": "string"},
                                    "title": {"type": "string"},
                                    "project": {"type": "string"}
                                },
                                "required": ["content"]
                            }
                        },
                        {
                            "name": "search_conversations",
                            "description": "Search stored conversations",
                            "inputSchema": {
                                "type": "object",
                                "properties": {
                                    "query": {"type": "string"},
                                    "project": {"type": "string"}
                                },
                                "required": ["query"]
                            }
                        }
                    ]
                }
            
            elif request.get("method") == "tools/call":
                tool_name = request["params"]["name"]
                args = request["params"]["arguments"]
                
                if tool_name == "store_conversation":
                    conv_id = self.vault.store_conversation(
                        content=args["content"],
                        title=args.get("title", ""),
                        project=args.get("project", "default")
                    )
                    return {
                        "content": [{"type": "text", "text": f"✅ Stored conversation: {conv_id}"}]
                    }
                
                elif tool_name == "search_conversations":
                    results = self.vault.search_conversations(
                        query=args["query"],
                        project=args.get("project")
                    )
                    result_text = f"Found {len(results)} conversations:\n"
                    for r in results:
                        result_text += f"• {r['title']} ({r['project']}) - {r['timestamp'][:10]}\n"
                    
                    return {
                        "content": [{"type": "text", "text": result_text}]
                    }
            
            return {"error": "Unknown method"}
        
        except Exception as e:
            return {"error": str(e)}
    
    async def run(self):
        while True:
            try:
                line = sys.stdin.readline()
                if not line:
                    break
                
                request = json.loads(line.strip())
                response = await self.handle_request(request)
                
                print(json.dumps(response))
                sys.stdout.flush()
            
            except Exception as e:
                error_response = {"error": str(e)}
                print(json.dumps(error_response))
                sys.stdout.flush()

if __name__ == "__main__":
    server = SimpleMCPServer()
    asyncio.run(server.run())
