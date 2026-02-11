#!/usr/bin/env python3
"""
Simple MCP Rate Limiter Server
"""

import json
import sys
import asyncio
from simple_rate_limiter import RateLimiter

class SimpleMCPRateLimiter:
    def __init__(self):
        self.limiter = RateLimiter()
    
    async def handle_request(self, request):
        try:
            if request.get("method") == "tools/list":
                return {
                    "tools": [
                        {
                            "name": "start_session",
                            "description": "Start rate limiting session",
                            "inputSchema": {
                                "type": "object",
                                "properties": {
                                    "plan": {"type": "string", "enum": ["free", "pro", "team"]}
                                }
                            }
                        },
                        {
                            "name": "track_message",
                            "description": "Track message token usage",
                            "inputSchema": {
                                "type": "object",
                                "properties": {
                                    "message": {"type": "string"}
                                },
                                "required": ["message"]
                            }
                        },
                        {
                            "name": "optimize_message",
                            "description": "Optimize message to reduce tokens",
                            "inputSchema": {
                                "type": "object",
                                "properties": {
                                    "message": {"type": "string"}
                                },
                                "required": ["message"]
                            }
                        },
                        {
                            "name": "get_stats",
                            "description": "Get usage statistics",
                            "inputSchema": {
                                "type": "object",
                                "properties": {
                                    "days": {"type": "integer"}
                                }
                            }
                        }
                    ]
                }
            
            elif request.get("method") == "tools/call":
                tool_name = request["params"]["name"]
                args = request["params"]["arguments"]
                
                if tool_name == "start_session":
                    plan = args.get("plan", "pro")
                    session_id = self.limiter.start_session(plan)
                    return {
                        "content": [{"type": "text", "text": f"✅ Started {plan} session: {session_id}"}]
                    }
                
                elif tool_name == "track_message":
                    result = self.limiter.track_message(args["message"])
                    return {
                        "content": [{"type": "text", "text": f"✅ Tracked: {result['tokens']} tokens, {result['length']} characters"}]
                    }
                
                elif tool_name == "optimize_message":
                    result = self.limiter.optimize_message(args["message"])
                    response_text = f"Original: {result['original_tokens']} tokens\n"
                    response_text += f"Optimized: {result['optimized_tokens']} tokens\n"
                    response_text += f"Saved: {result['tokens_saved']} tokens\n"
                    if result['tokens_saved'] > 0:
                        response_text += f"Optimized message: {result['optimized_message']}"
                    
                    return {
                        "content": [{"type": "text", "text": response_text}]
                    }
                
                elif tool_name == "get_stats":
                    days = args.get("days", 7)
                    stats = self.limiter.get_usage_stats(days)
                    response_text = f"Usage stats (last {stats['period_days']} days):\n"
                    response_text += f"Messages: {stats['total_messages']}\n"
                    response_text += f"Total tokens: {stats['total_tokens']}\n"
                    response_text += f"Avg tokens/message: {stats['avg_tokens_per_message']}"
                    
                    return {
                        "content": [{"type": "text", "text": response_text}]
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
    server = SimpleMCPRateLimiter()
    asyncio.run(server.run())
