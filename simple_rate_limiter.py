#!/usr/bin/env python3
"""
Simple Rate Limiter - Working standalone version
"""

import json
import sqlite3
import datetime
import sys
import re
from typing import Dict, List

class RateLimiter:
    def __init__(self, db_path: str = "rate_limiter.db"):
        self.db_path = db_path
        self.init_database()
        self.current_session = None
    
    def init_database(self):
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS usage_tracking (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT NOT NULL,
                session_id TEXT,
                message TEXT NOT NULL,
                message_length INTEGER NOT NULL,
                estimated_tokens INTEGER NOT NULL,
                plan_type TEXT DEFAULT 'pro'
            )
        ''')
        conn.commit()
        conn.close()
        print("✅ Rate limiter database initialized")
    
    def count_tokens(self, text: str) -> int:
        # Simple approximation: 1 token ≈ 0.75 words
        words = len(text.split())
        return int(words * 1.33)
    
    def start_session(self, plan_type: str = "pro"):
        self.current_session = f"session_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}"
        print(f"✅ Started {plan_type} session: {self.current_session}")
        return self.current_session
    
    def track_message(self, message: str):
        if not self.current_session:
            self.start_session()
        
        tokens = self.count_tokens(message)
        
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        cursor.execute('''
            INSERT INTO usage_tracking 
            (timestamp, session_id, message, message_length, estimated_tokens)
            VALUES (?, ?, ?, ?, ?)
        ''', (datetime.datetime.now().isoformat(), self.current_session, message[:500], len(message), tokens))
        conn.commit()
        conn.close()
        
        return {
            'tokens': tokens,
            'length': len(message),
            'session': self.current_session
        }
    
    def optimize_message(self, message: str):
        original_tokens = self.count_tokens(message)
        optimized = message
        
        # Remove excessive whitespace
        optimized = re.sub(r'\s+', ' ', optimized).strip()
        
        # Simplify verbose phrases
        replacements = [
            ('I would like to', 'I want to'),
            ('Could you please', 'Please'),
            ('I am wondering if', 'Can'),
            ('It would be great if', 'Please'),
            ('in order to', 'to'),
            ('due to the fact that', 'because'),
        ]
        
        for old, new in replacements:
            optimized = re.sub(old, new, optimized, flags=re.IGNORECASE)
        
        optimized_tokens = self.count_tokens(optimized)
        saved = original_tokens - optimized_tokens
        
        return {
            'original_tokens': original_tokens,
            'optimized_tokens': optimized_tokens,
            'tokens_saved': saved,
            'optimized_message': optimized
        }
    
    def get_usage_stats(self, days: int = 7):
        start_date = datetime.datetime.now() - datetime.timedelta(days=days)
        
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        cursor.execute('''
            SELECT COUNT(*), SUM(estimated_tokens), AVG(estimated_tokens)
            FROM usage_tracking 
            WHERE timestamp > ?
        ''', (start_date.isoformat(),))
        
        result = cursor.fetchone()
        conn.close()
        
        return {
            'period_days': days,
            'total_messages': result[0] or 0,
            'total_tokens': result[1] or 0,
            'avg_tokens_per_message': round(result[2] or 0, 1)
        }

def main():
    limiter = RateLimiter()
    
    if len(sys.argv) < 2:
        print("Rate Limiter Commands:")
        print("  start [plan] - Start session (free/pro/team)")
        print("  track <message> - Track message usage")
        print("  optimize <message> - Optimize message")
        print("  stats [days] - Get usage statistics")
        print("  count <text> - Count tokens in text")
        return
    
    command = sys.argv[1]
    
    if command == "start":
        plan = sys.argv[2] if len(sys.argv) > 2 else "pro"
        session_id = limiter.start_session(plan)
        print(f"Session started: {session_id}")
    
    elif command == "track":
        if len(sys.argv) < 3:
            print("Usage: track <message>")
            return
        
        message = " ".join(sys.argv[2:])
        result = limiter.track_message(message)
        print(f"✅ Tracked: {result['tokens']} tokens, {result['length']} chars")
    
    elif command == "optimize":
        if len(sys.argv) < 3:
            print("Usage: optimize <message>")
            return
        
        message = " ".join(sys.argv[2:])
        result = limiter.optimize_message(message)
        print(f"Original: {result['original_tokens']} tokens")
        print(f"Optimized: {result['optimized_tokens']} tokens")
        print(f"Saved: {result['tokens_saved']} tokens")
        if result['tokens_saved'] > 0:
            print(f"Optimized message: {result['optimized_message']}")
    
    elif command == "count":
        if len(sys.argv) < 3:
            print("Usage: count <text>")
            return
        
        text = " ".join(sys.argv[2:])
        tokens = limiter.count_tokens(text)
        print(f"Token count: {tokens}")
    
    elif command == "stats":
        days = int(sys.argv[2]) if len(sys.argv) > 2 else 7
        stats = limiter.get_usage_stats(days)
        print(f"Usage stats (last {stats['period_days']} days):")
        print(f"  Messages: {stats['total_messages']}")
        print(f"  Total tokens: {stats['total_tokens']}")
        print(f"  Avg tokens/message: {stats['avg_tokens_per_message']}")

if __name__ == "__main__":
    main()
