#!/usr/bin/env python3
"""
Simple Memory Vault - Working standalone version
"""

import json
import sqlite3
import datetime
import hashlib
import sys
from typing import Dict, List, Optional

class MemoryVault:
    def __init__(self, db_path: str = "memory_vault.db"):
        self.db_path = db_path
        self.init_database()
    
    def init_database(self):
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS conversations (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                summary TEXT NOT NULL,
                content TEXT NOT NULL,
                tags TEXT NOT NULL,
                project TEXT NOT NULL,
                timestamp TEXT NOT NULL
            )
        ''')
        conn.commit()
        conn.close()
        print("✅ Memory vault database initialized")
    
    def store_conversation(self, content: str, title: str = "", project: str = "default", tags: List[str] = None):
        conv_id = hashlib.md5(content.encode()).hexdigest()[:12]
        if not title:
            title = content[:50] + "..." if len(content) > 50 else content
        
        summary = content[:200] + "..." if len(content) > 200 else content
        
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        cursor.execute('''
            INSERT OR REPLACE INTO conversations 
            (id, title, summary, content, tags, project, timestamp)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        ''', (conv_id, title, summary, content, json.dumps(tags or []), project, datetime.datetime.now().isoformat()))
        conn.commit()
        conn.close()
        return conv_id
    
    def search_conversations(self, query: str, project: str = None, limit: int = 10):
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        where_conditions = ["(content LIKE ? OR title LIKE ? OR summary LIKE ?)"]
        params = [f"%{query}%", f"%{query}%", f"%{query}%"]
        
        if project:
            where_conditions.append("project = ?")
            params.append(project)
        
        sql = f'''
            SELECT id, title, summary, project, timestamp 
            FROM conversations 
            WHERE {" AND ".join(where_conditions)}
            ORDER BY timestamp DESC 
            LIMIT ?
        '''
        params.append(limit)
        
        cursor.execute(sql, params)
        results = cursor.fetchall()
        conn.close()
        
        return [
            {
                'id': row[0],
                'title': row[1],
                'summary': row[2],
                'project': row[3],
                'timestamp': row[4]
            }
            for row in results
        ]
    
    def get_conversation(self, conv_id: str):
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        cursor.execute('SELECT * FROM conversations WHERE id = ?', (conv_id,))
        row = cursor.fetchone()
        conn.close()
        
        if row:
            return {
                'id': row[0],
                'title': row[1],
                'summary': row[2],
                'content': row[3],
                'tags': json.loads(row[4]),
                'project': row[5],
                'timestamp': row[6]
            }
        return None

def main():
    vault = MemoryVault()
    
    if len(sys.argv) < 2:
        print("Memory Vault Commands:")
        print("  store <content> [title] [project] - Store conversation")
        print("  search <query> [project] - Search conversations")
        print("  get <id> - Get specific conversation")
        print("  list - List recent conversations")
        return
    
    command = sys.argv[1]
    
    if command == "store":
        if len(sys.argv) < 3:
            print("Usage: store <content> [title] [project]")
            return
        
        content = sys.argv[2]
        title = sys.argv[3] if len(sys.argv) > 3 else ""
        project = sys.argv[4] if len(sys.argv) > 4 else "default"
        
        conv_id = vault.store_conversation(content, title, project)
        print(f"✅ Stored conversation: {conv_id}")
    
    elif command == "search":
        if len(sys.argv) < 3:
            print("Usage: search <query> [project]")
            return
        
        query = sys.argv[2]
        project = sys.argv[3] if len(sys.argv) > 3 else None
        
        results = vault.search_conversations(query, project)
        print(f"Found {len(results)} conversations:")
        for r in results:
            print(f"  {r['id']}: {r['title']} ({r['project']}) - {r['timestamp'][:10]}")
    
    elif command == "get":
        if len(sys.argv) < 3:
            print("Usage: get <conversation_id>")
            return
        
        conv_id = sys.argv[2]
        result = vault.get_conversation(conv_id)
        if result:
            print(f"Title: {result['title']}")
            print(f"Project: {result['project']}")
            print(f"Date: {result['timestamp']}")
            print(f"Content: {result['content']}")
        else:
            print("Conversation not found")
    
    elif command == "list":
        results = vault.search_conversations("", limit=20)
        print(f"Recent {len(results)} conversations:")
        for r in results:
            print(f"  {r['id']}: {r['title'][:50]}... ({r['project']})")

if __name__ == "__main__":
    main()
