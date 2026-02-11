#!/usr/bin/env python3
"""
Claude Memory Vault - MCP Server
Persistent memory storage that maintains context across conversations

Features:
- Auto-saves conversation summaries and key information
- Semantic search across all historical conversations  
- Project-based organization with tags and folders
- Context injection for new conversations
- Export/import functionality
"""

import asyncio
import json
import sqlite3
import hashlib
import datetime
from pathlib import Path
from typing import Dict, List, Optional, Any
from dataclasses import dataclass, asdict
import numpy as np
from sentence_transformers import SentenceTransformer
import faiss

from mcp.server.models import InitializationOptions
from mcp.server import NotificationOptions, Server
from mcp.types import (
    Resource, Tool, TextContent, ImageContent, EmbeddedResource,
    LoggingLevel
)
from pydantic import AnyUrl


@dataclass
class ConversationMemory:
    id: str
    title: str
    summary: str
    key_points: List[str]
    tags: List[str]
    project: str
    timestamp: datetime.datetime
    full_content: str
    embeddings: Optional[List[float]] = None


@dataclass
class ProjectFolder:
    name: str
    description: str
    tags: List[str]
    created_at: datetime.datetime


class MemoryVault:
    def __init__(self, db_path: str = "memory_vault.db"):
        self.db_path = db_path
        self.embedder = SentenceTransformer('all-MiniLM-L6-v2')
        self.index = None
        self.memory_cache = {}
        self.init_database()
        self.load_index()
    
    def init_database(self):
        """Initialize SQLite database for memory storage"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        # Conversations table
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS conversations (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                summary TEXT NOT NULL,
                key_points TEXT NOT NULL,
                tags TEXT NOT NULL,
                project TEXT NOT NULL,
                timestamp TEXT NOT NULL,
                full_content TEXT NOT NULL,
                embeddings BLOB
            )
        ''')
        
        # Projects table
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS projects (
                name TEXT PRIMARY KEY,
                description TEXT NOT NULL,
                tags TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
        ''')
        
        # Search index table
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS search_index (
                conversation_id TEXT,
                chunk_id INTEGER,
                chunk_text TEXT,
                embeddings BLOB,
                FOREIGN KEY (conversation_id) REFERENCES conversations (id)
            )
        ''')
        
        conn.commit()
        conn.close()
    
    def load_index(self):
        """Load FAISS vector index for semantic search"""
        try:
            self.index = faiss.read_index("memory_vault.index")
        except:
            # Create new index if none exists
            self.index = faiss.IndexFlatIP(384)  # MiniLM embedding dimension
    
    def save_index(self):
        """Save FAISS index to disk"""
        faiss.write_index(self.index, "memory_vault.index")
    
    def generate_conversation_id(self, content: str) -> str:
        """Generate unique ID for conversation"""
        return hashlib.md5(content.encode()).hexdigest()[:12]
    
    def extract_summary(self, content: str, max_length: int = 200) -> str:
        """Extract summary from conversation content"""
        # Simple extractive summarization - first few sentences
        sentences = content.split('. ')
        summary = ""
        for sentence in sentences:
            if len(summary + sentence) < max_length:
                summary += sentence + ". "
            else:
                break
        return summary.strip()
    
    def extract_key_points(self, content: str) -> List[str]:
        """Extract key points from conversation"""
        # Look for bullet points, numbered lists, or important statements
        lines = content.split('\n')
        key_points = []
        
        for line in lines:
            line = line.strip()
            # Detect bullet points or numbered items
            if (line.startswith('•') or line.startswith('-') or 
                line.startswith('*') or line.match(r'^\d+\.')):
                key_points.append(line)
            # Detect questions or important statements
            elif '?' in line or line.startswith('Important:') or line.startswith('Note:'):
                key_points.append(line)
        
        return key_points[:10]  # Limit to top 10 key points
    
    def auto_tag_content(self, content: str) -> List[str]:
        """Automatically generate tags based on content"""
        # Simple keyword extraction
        import re
        
        # Common technical and domain keywords
        tag_patterns = {
            'coding': ['code', 'function', 'class', 'variable', 'programming', 'python', 'javascript'],
            'data': ['data', 'analysis', 'dataset', 'csv', 'database', 'sql'],
            'ai': ['ai', 'machine learning', 'model', 'training', 'neural'],
            'business': ['strategy', 'market', 'business', 'revenue', 'customer'],
            'research': ['research', 'study', 'analysis', 'findings', 'results'],
            'creative': ['design', 'writing', 'content', 'creative', 'story']
        }
        
        content_lower = content.lower()
        detected_tags = []
        
        for tag, keywords in tag_patterns.items():
            if any(keyword in content_lower for keyword in keywords):
                detected_tags.append(tag)
        
        return detected_tags
    
    async def store_conversation(self, content: str, title: str = "", 
                                project: str = "default", custom_tags: List[str] = None) -> str:
        """Store a conversation in memory vault"""
        conv_id = self.generate_conversation_id(content)
        
        if not title:
            title = content[:50] + "..." if len(content) > 50 else content
        
        summary = self.extract_summary(content)
        key_points = self.extract_key_points(content)
        auto_tags = self.auto_tag_content(content)
        
        all_tags = list(set(auto_tags + (custom_tags or [])))
        
        # Generate embeddings
        embeddings = self.embedder.encode(content).tolist()
        
        memory = ConversationMemory(
            id=conv_id,
            title=title,
            summary=summary,
            key_points=key_points,
            tags=all_tags,
            project=project,
            timestamp=datetime.datetime.now(),
            full_content=content,
            embeddings=embeddings
        )
        
        # Store in database
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        cursor.execute('''
            INSERT OR REPLACE INTO conversations 
            (id, title, summary, key_points, tags, project, timestamp, full_content, embeddings)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', (
            conv_id, title, summary, 
            json.dumps(key_points), json.dumps(all_tags), project,
            memory.timestamp.isoformat(), content,
            json.dumps(embeddings)
        ))
        
        conn.commit()
        conn.close()
        
        # Add to search index
        self.index.add(np.array([embeddings], dtype=np.float32))
        self.save_index()
        
        self.memory_cache[conv_id] = memory
        return conv_id
    
    async def search_memories(self, query: str, limit: int = 10, 
                            project: str = None, tags: List[str] = None) -> List[ConversationMemory]:
        """Semantic search across stored memories"""
        query_embedding = self.embedder.encode([query])
        
        # Search using FAISS
        scores, indices = self.index.search(query_embedding, limit * 2)  # Get more for filtering
        
        # Load memories from database
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        results = []
        for i, idx in enumerate(indices[0]):
            if idx == -1:  # No more results
                break
                
            # Get conversation by index (this is simplified - in practice you'd need better mapping)
            cursor.execute('SELECT * FROM conversations ORDER BY timestamp DESC LIMIT 1 OFFSET ?', (int(idx),))
            row = cursor.fetchone()
            
            if row:
                memory = ConversationMemory(
                    id=row[0], title=row[1], summary=row[2],
                    key_points=json.loads(row[3]), tags=json.loads(row[4]),
                    project=row[5], timestamp=datetime.datetime.fromisoformat(row[6]),
                    full_content=row[7]
                )
                
                # Apply filters
                if project and memory.project != project:
                    continue
                if tags and not any(tag in memory.tags for tag in tags):
                    continue
                
                results.append(memory)
                
                if len(results) >= limit:
                    break
        
        conn.close()
        return results
    
    async def get_context_for_conversation(self, query: str, max_context: int = 3000) -> str:
        """Get relevant context from past conversations for injection"""
        relevant_memories = await self.search_memories(query, limit=5)
        
        context_parts = []
        current_length = 0
        
        for memory in relevant_memories:
            context_snippet = f"[Previous conversation - {memory.title}]\n"
            context_snippet += f"Summary: {memory.summary}\n"
            context_snippet += f"Key points: {', '.join(memory.key_points[:3])}\n\n"
            
            if current_length + len(context_snippet) <= max_context:
                context_parts.append(context_snippet)
                current_length += len(context_snippet)
            else:
                break
        
        return "=== RELEVANT CONTEXT FROM MEMORY VAULT ===\n" + "".join(context_parts) + "=== END CONTEXT ===\n"
    
    async def create_project(self, name: str, description: str = "", tags: List[str] = None) -> None:
        """Create a new project folder"""
        project = ProjectFolder(
            name=name,
            description=description,
            tags=tags or [],
            created_at=datetime.datetime.now()
        )
        
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        cursor.execute('''
            INSERT OR REPLACE INTO projects (name, description, tags, created_at)
            VALUES (?, ?, ?, ?)
        ''', (name, description, json.dumps(tags or []), project.created_at.isoformat()))
        
        conn.commit()
        conn.close()
    
    async def export_memories(self, project: str = None) -> Dict[str, Any]:
        """Export memories to JSON format"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        if project:
            cursor.execute('SELECT * FROM conversations WHERE project = ?', (project,))
        else:
            cursor.execute('SELECT * FROM conversations')
        
        rows = cursor.fetchall()
        conversations = []
        
        for row in rows:
            conversations.append({
                'id': row[0],
                'title': row[1],
                'summary': row[2],
                'key_points': json.loads(row[3]),
                'tags': json.loads(row[4]),
                'project': row[5],
                'timestamp': row[6],
                'full_content': row[7]
            })
        
        conn.close()
        
        return {
            'export_date': datetime.datetime.now().isoformat(),
            'total_conversations': len(conversations),
            'project_filter': project,
            'conversations': conversations
        }


# MCP Server Implementation
server = Server("claude-memory-vault")
vault = MemoryVault()


@server.list_resources()
async def handle_list_resources() -> list[Resource]:
    """List available memory vault resources"""
    return [
        Resource(
            uri=AnyUrl("memory://conversations"),
            name="All Conversations",
            description="Access to all stored conversations",
            mimeType="application/json"
        ),
        Resource(
            uri=AnyUrl("memory://projects"),
            name="Projects",
            description="Access to project organization",
            mimeType="application/json"
        )
    ]


@server.read_resource()
async def handle_read_resource(uri: AnyUrl) -> str:
    """Read memory vault resources"""
    if str(uri) == "memory://conversations":
        # Return recent conversations summary
        conn = sqlite3.connect(vault.db_path)
        cursor = conn.cursor()
        cursor.execute('SELECT id, title, summary, timestamp FROM conversations ORDER BY timestamp DESC LIMIT 20')
        rows = cursor.fetchall()
        conn.close()
        
        conversations = [
            {
                'id': row[0],
                'title': row[1], 
                'summary': row[2],
                'timestamp': row[3]
            }
            for row in rows
        ]
        
        return json.dumps({
            'total_conversations': len(conversations),
            'recent_conversations': conversations
        }, indent=2)
    
    elif str(uri) == "memory://projects":
        conn = sqlite3.connect(vault.db_path)
        cursor = conn.cursor()
        cursor.execute('SELECT * FROM projects')
        rows = cursor.fetchall()
        conn.close()
        
        projects = [
            {
                'name': row[0],
                'description': row[1],
                'tags': json.loads(row[2]),
                'created_at': row[3]
            }
            for row in rows
        ]
        
        return json.dumps({'projects': projects}, indent=2)
    
    raise ValueError(f"Unknown resource: {uri}")


@server.list_tools()
async def handle_list_tools() -> list[Tool]:
    """List available memory vault tools"""
    return [
        Tool(
            name="store_conversation",
            description="Store a conversation in the memory vault",
            inputSchema={
                "type": "object",
                "properties": {
                    "content": {"type": "string", "description": "Full conversation content"},
                    "title": {"type": "string", "description": "Conversation title (optional)"},
                    "project": {"type": "string", "description": "Project name (default: 'default')"},
                    "tags": {"type": "array", "items": {"type": "string"}, "description": "Custom tags"}
                },
                "required": ["content"]
            }
        ),
        Tool(
            name="search_memories",
            description="Search stored conversations semantically",
            inputSchema={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Search query"},
                    "limit": {"type": "integer", "description": "Max results (default: 10)"},
                    "project": {"type": "string", "description": "Filter by project"},
                    "tags": {"type": "array", "items": {"type": "string"}, "description": "Filter by tags"}
                },
                "required": ["query"]
            }
        ),
        Tool(
            name="get_context",
            description="Get relevant context from memory vault for current conversation",
            inputSchema={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Current conversation topic/query"},
                    "max_context": {"type": "integer", "description": "Max context length (default: 3000)"}
                },
                "required": ["query"]
            }
        ),
        Tool(
            name="create_project",
            description="Create a new project folder for organizing conversations",
            inputSchema={
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "Project name"},
                    "description": {"type": "string", "description": "Project description"},
                    "tags": {"type": "array", "items": {"type": "string"}, "description": "Project tags"}
                },
                "required": ["name"]
            }
        ),
        Tool(
            name="export_memories",
            description="Export conversations to JSON format",
            inputSchema={
                "type": "object",
                "properties": {
                    "project": {"type": "string", "description": "Export specific project (optional)"}
                }
            }
        )
    ]


@server.call_tool()
async def handle_call_tool(name: str, arguments: dict) -> list[TextContent]:
    """Handle tool calls"""
    try:
        if name == "store_conversation":
            conv_id = await vault.store_conversation(
                content=arguments["content"],
                title=arguments.get("title", ""),
                project=arguments.get("project", "default"),
                custom_tags=arguments.get("tags", [])
            )
            return [TextContent(
                type="text",
                text=f"Conversation stored successfully with ID: {conv_id}"
            )]
        
        elif name == "search_memories":
            memories = await vault.search_memories(
                query=arguments["query"],
                limit=arguments.get("limit", 10),
                project=arguments.get("project"),
                tags=arguments.get("tags")
            )
            
            results = []
            for memory in memories:
                results.append({
                    'id': memory.id,
                    'title': memory.title,
                    'summary': memory.summary,
                    'tags': memory.tags,
                    'project': memory.project,
                    'timestamp': memory.timestamp.isoformat()
                })
            
            return [TextContent(
                type="text",
                text=json.dumps({'results': results, 'total_found': len(results)}, indent=2)
            )]
        
        elif name == "get_context":
            context = await vault.get_context_for_conversation(
                query=arguments["query"],
                max_context=arguments.get("max_context", 3000)
            )
            return [TextContent(type="text", text=context)]
        
        elif name == "create_project":
            await vault.create_project(
                name=arguments["name"],
                description=arguments.get("description", ""),
                tags=arguments.get("tags", [])
            )
            return [TextContent(
                type="text",
                text=f"Project '{arguments['name']}' created successfully"
            )]
        
        elif name == "export_memories":
            export_data = await vault.export_memories(
                project=arguments.get("project")
            )
            return [TextContent(
                type="text",
                text=json.dumps(export_data, indent=2)
            )]
        
        else:
            raise ValueError(f"Unknown tool: {name}")
    
    except Exception as e:
        return [TextContent(
            type="text",
            text=f"Error: {str(e)}"
        )]


async def main():
    # Use stdin/stdout streams for communication
    async with server.run_stdio() as (read_stream, write_stream):
        await server.run(
            read_stream,
            write_stream,
            InitializationOptions(
                server_name="claude-memory-vault",
                server_version="1.0.0",
                capabilities=server.get_capabilities(
                    notification_options=NotificationOptions(),
                    experimental_capabilities={}
                )
            )
        )


if __name__ == "__main__":
    asyncio.run(main())