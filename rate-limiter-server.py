#!/usr/bin/env python3
"""
Smart Rate Limiter - MCP Server
Intelligent token usage monitoring and optimization for Claude

Features:
- Real-time token consumption tracking
- Predictive warnings before hitting limits
- Message optimization suggestions to reduce token usage
- Automatic conversation splitting at optimal points
- Usage analytics and patterns
- Multi-account management for limit distribution
"""

import asyncio
import json
import sqlite3
import datetime
import re
import tiktoken
from pathlib import Path
from typing import Dict, List, Optional, Any, Tuple
from dataclasses import dataclass, asdict
from enum import Enum

from mcp.server.models import InitializationOptions
from mcp.server import NotificationOptions, Server
from mcp.types import (
    Resource, Tool, TextContent, ImageContent, EmbeddedResource,
    LoggingLevel
)
from pydantic import AnyUrl


class PlanType(Enum):
    FREE = "free"
    PRO = "pro"
    TEAM = "team"
    ENTERPRISE = "enterprise"


@dataclass
class UsageLimits:
    plan_type: PlanType
    messages_per_hour: int
    messages_per_day: int
    tokens_per_message: int
    reset_time_hours: int
    cost_per_token: float = 0.0


@dataclass
class UsageSession:
    session_id: str
    start_time: datetime.datetime
    messages_sent: int
    tokens_used: int
    plan_type: PlanType
    warnings_sent: int
    optimizations_suggested: int


@dataclass
class TokenUsage:
    timestamp: datetime.datetime
    message_tokens: int
    response_tokens: int
    total_tokens: int
    conversation_id: str
    optimization_applied: bool = False


@dataclass
class OptimizationSuggestion:
    original_message: str
    optimized_message: str
    tokens_saved: int
    optimization_type: str
    confidence: float


class SmartRateLimiter:
    def __init__(self, db_path: str = "rate_limiter.db"):
        self.db_path = db_path
        self.current_session = None
        self.tokenizer = tiktoken.get_encoding("cl100k_base")  # GPT-4 tokenizer as approximation
        
        # Claude usage limits (approximate values based on user reports)
        self.plan_limits = {
            PlanType.FREE: UsageLimits(PlanType.FREE, 5, 50, 4000, 3, 0.0),
            PlanType.PRO: UsageLimits(PlanType.PRO, 20, 300, 8000, 5, 0.015),
            PlanType.TEAM: UsageLimits(PlanType.TEAM, 50, 1000, 8000, 8, 0.015),
            PlanType.ENTERPRISE: UsageLimits(PlanType.ENTERPRISE, 100, 5000, 8000, 24, 0.015)
        }
        
        self.init_database()
    
    def init_database(self):
        """Initialize SQLite database for usage tracking"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        # Usage sessions table
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS usage_sessions (
                session_id TEXT PRIMARY KEY,
                start_time TEXT NOT NULL,
                end_time TEXT,
                messages_sent INTEGER DEFAULT 0,
                tokens_used INTEGER DEFAULT 0,
                plan_type TEXT NOT NULL,
                warnings_sent INTEGER DEFAULT 0,
                optimizations_suggested INTEGER DEFAULT 0
            )
        ''')
        
        # Token usage tracking
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS token_usage (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT NOT NULL,
                session_id TEXT NOT NULL,
                message_tokens INTEGER NOT NULL,
                response_tokens INTEGER NOT NULL,
                total_tokens INTEGER NOT NULL,
                conversation_id TEXT,
                optimization_applied BOOLEAN DEFAULT FALSE,
                FOREIGN KEY (session_id) REFERENCES usage_sessions (session_id)
            )
        ''')
        
        # Optimization suggestions
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS optimizations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT NOT NULL,
                original_message TEXT NOT NULL,
                optimized_message TEXT NOT NULL,
                tokens_saved INTEGER NOT NULL,
                optimization_type TEXT NOT NULL,
                confidence REAL NOT NULL,
                applied BOOLEAN DEFAULT FALSE
            )
        ''')
        
        # Account management
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS accounts (
                account_id TEXT PRIMARY KEY,
                plan_type TEXT NOT NULL,
                api_key_hash TEXT,
                daily_reset_time TEXT NOT NULL,
                custom_limits TEXT,
                is_active BOOLEAN DEFAULT TRUE
            )
        ''')
        
        conn.commit()
        conn.close()
    
    def count_tokens(self, text: str) -> int:
        """Count tokens in text using tiktoken"""
        try:
            return len(self.tokenizer.encode(text))
        except Exception:
            # Fallback to word count approximation
            return len(text.split()) * 1.3  # Rough approximation
    
    def estimate_response_tokens(self, message_tokens: int) -> int:
        """Estimate response tokens based on message length"""
        # Simple heuristic: response is usually 1.5-3x the input for complex queries
        base_response = min(message_tokens * 2, 1000)
        return int(base_response)
    
    async def start_session(self, plan_type: PlanType, account_id: str = "default") -> str:
        """Start a new usage tracking session"""
        session_id = f"session_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}"
        
        self.current_session = UsageSession(
            session_id=session_id,
            start_time=datetime.datetime.now(),
            messages_sent=0,
            tokens_used=0,
            plan_type=plan_type,
            warnings_sent=0,
            optimizations_suggested=0
        )
        
        # Store in database
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        cursor.execute('''
            INSERT INTO usage_sessions 
            (session_id, start_time, plan_type)
            VALUES (?, ?, ?)
        ''', (session_id, self.current_session.start_time.isoformat(), plan_type.value))
        
        conn.commit()
        conn.close()
        
        return session_id
    
    async def track_message(self, message: str, conversation_id: str = "", 
                          estimated_response: bool = True) -> Dict[str, Any]:
        """Track token usage for a message"""
        if not self.current_session:
            await self.start_session(PlanType.PRO)  # Default to Pro
        
        message_tokens = self.count_tokens(message)
        response_tokens = self.estimate_response_tokens(message_tokens) if estimated_response else 0
        total_tokens = message_tokens + response_tokens
        
        # Update session
        self.current_session.messages_sent += 1
        self.current_session.tokens_used += total_tokens
        
        # Store usage record
        usage = TokenUsage(
            timestamp=datetime.datetime.now(),
            message_tokens=message_tokens,
            response_tokens=response_tokens,
            total_tokens=total_tokens,
            conversation_id=conversation_id
        )
        
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        cursor.execute('''
            INSERT INTO token_usage 
            (timestamp, session_id, message_tokens, response_tokens, total_tokens, conversation_id)
            VALUES (?, ?, ?, ?, ?, ?)
        ''', (
            usage.timestamp.isoformat(),
            self.current_session.session_id,
            message_tokens,
            response_tokens,
            total_tokens,
            conversation_id
        ))
        
        # Update session in database
        cursor.execute('''
            UPDATE usage_sessions 
            SET messages_sent = ?, tokens_used = ?
            WHERE session_id = ?
        ''', (
            self.current_session.messages_sent,
            self.current_session.tokens_used,
            self.current_session.session_id
        ))
        
        conn.commit()
        conn.close()
        
        # Check for limit warnings
        warnings = await self.check_limits()
        
        return {
            'message_tokens': message_tokens,
            'estimated_response_tokens': response_tokens,
            'total_tokens': total_tokens,
            'session_total': self.current_session.tokens_used,
            'session_messages': self.current_session.messages_sent,
            'warnings': warnings,
            'limits': self.get_current_limits()
        }
    
    async def check_limits(self) -> List[Dict[str, Any]]:
        """Check if approaching usage limits"""
        if not self.current_session:
            return []
        
        limits = self.plan_limits[self.current_session.plan_type]
        warnings = []
        
        # Check message limits
        hourly_usage = await self.get_hourly_usage()
        daily_usage = await self.get_daily_usage()
        
        # Hourly message warning
        if hourly_usage['messages'] >= limits.messages_per_hour * 0.8:
            warnings.append({
                'type': 'hourly_message_limit',
                'severity': 'high' if hourly_usage['messages'] >= limits.messages_per_hour * 0.9 else 'medium',
                'current': hourly_usage['messages'],
                'limit': limits.messages_per_hour,
                'time_to_reset': limits.reset_time_hours * 60,  # minutes
                'suggestion': 'Consider waiting before sending more messages or optimize message length'
            })
        
        # Daily message warning
        if daily_usage['messages'] >= limits.messages_per_day * 0.8:
            warnings.append({
                'type': 'daily_message_limit',
                'severity': 'high' if daily_usage['messages'] >= limits.messages_per_day * 0.9 else 'medium',
                'current': daily_usage['messages'],
                'limit': limits.messages_per_day,
                'time_to_reset': 24 * 60,  # minutes until daily reset
                'suggestion': 'Consider splitting complex queries or using message optimization'
            })
        
        # Token per message warning
        recent_usage = await self.get_recent_message_tokens()
        if recent_usage > limits.tokens_per_message * 0.8:
            warnings.append({
                'type': 'message_token_limit',
                'severity': 'high' if recent_usage > limits.tokens_per_message * 0.9 else 'medium',
                'current': recent_usage,
                'limit': limits.tokens_per_message,
                'suggestion': 'Current message is very long. Consider breaking it into smaller parts'
            })
        
        return warnings
    
    async def get_hourly_usage(self) -> Dict[str, int]:
        """Get usage in the last hour"""
        hour_ago = datetime.datetime.now() - datetime.timedelta(hours=1)
        
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        cursor.execute('''
            SELECT COUNT(*), COALESCE(SUM(total_tokens), 0)
            FROM token_usage 
            WHERE timestamp > ? AND session_id = ?
        ''', (hour_ago.isoformat(), self.current_session.session_id if self.current_session else ""))
        
        result = cursor.fetchone()
        conn.close()
        
        return {
            'messages': result[0] if result else 0,
            'tokens': result[1] if result else 0
        }
    
    async def get_daily_usage(self) -> Dict[str, int]:
        """Get usage in the last 24 hours"""
        day_ago = datetime.datetime.now() - datetime.timedelta(days=1)
        
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        cursor.execute('''
            SELECT COUNT(*), COALESCE(SUM(total_tokens), 0)
            FROM token_usage 
            WHERE timestamp > ?
        ''', (day_ago.isoformat(),))
        
        result = cursor.fetchone()
        conn.close()
        
        return {
            'messages': result[0] if result else 0,
            'tokens': result[1] if result else 0
        }
    
    async def get_recent_message_tokens(self) -> int:
        """Get token count of most recent message"""
        if not self.current_session:
            return 0
        
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        cursor.execute('''
            SELECT message_tokens 
            FROM token_usage 
            WHERE session_id = ?
            ORDER BY timestamp DESC 
            LIMIT 1
        ''', (self.current_session.session_id,))
        
        result = cursor.fetchone()
        conn.close()
        
        return result[0] if result else 0
    
    def get_current_limits(self) -> Dict[str, Any]:
        """Get current plan limits"""
        if not self.current_session:
            return {}
        
        limits = self.plan_limits[self.current_session.plan_type]
        return {
            'plan_type': limits.plan_type.value,
            'messages_per_hour': limits.messages_per_hour,
            'messages_per_day': limits.messages_per_day,
            'tokens_per_message': limits.tokens_per_message,
            'reset_time_hours': limits.reset_time_hours
        }
    
    async def optimize_message(self, message: str) -> OptimizationSuggestion:
        """Suggest optimizations to reduce token usage"""
        original_tokens = self.count_tokens(message)
        
        # Apply various optimization strategies
        optimized = message
        optimization_type = "none"
        
        # 1. Remove excessive whitespace and formatting
        if len(re.findall(r'\s+', message)) > 10:
            optimized = re.sub(r'\s+', ' ', message).strip()
            optimization_type = "whitespace_reduction"
        
        # 2. Simplify verbose language
        verbose_patterns = [
            (r'\bI would like to\b', 'I want to'),
            (r'\bCould you please\b', 'Please'),
            (r'\bI am wondering if\b', 'Can'),
            (r'\bIt would be great if\b', 'Please'),
            (r'\bin order to\b', 'to'),
            (r'\bdue to the fact that\b', 'because'),
            (r'\bfor the purpose of\b', 'for'),
            (r'\bat this point in time\b', 'now'),
        ]
        
        for pattern, replacement in verbose_patterns:
            if re.search(pattern, optimized, re.IGNORECASE):
                optimized = re.sub(pattern, replacement, optimized, flags=re.IGNORECASE)
                optimization_type = "verbose_reduction"
        
        # 3. Remove filler words
        filler_words = [
            r'\bactually\b', r'\bbasically\b', r'\bessentially\b',
            r'\bobviously\b', r'\bof course\b', r'\byou know\b',
            r'\blike\b(?!\s+this)', r'\bkind of\b', r'\bsort of\b'
        ]
        
        for filler in filler_words:
            if re.search(filler, optimized, re.IGNORECASE):
                optimized = re.sub(filler, '', optimized, flags=re.IGNORECASE)
                optimized = re.sub(r'\s+', ' ', optimized).strip()
                optimization_type = "filler_removal"
        
        # 4. Simplify complex sentences
        if len(message.split('.')) > 3 and 'and' in message.count('and') > 3:
            # Suggest breaking into bullet points
            sentences = message.split('.')
            if len(sentences) > 3:
                optimized = sentences[0] + ". Key points:\n"
                for i, sentence in enumerate(sentences[1:], 1):
                    if sentence.strip():
                        optimized += f"• {sentence.strip()}\n"
                optimization_type = "structure_simplification"
        
        optimized_tokens = self.count_tokens(optimized)
        tokens_saved = original_tokens - optimized_tokens
        
        # Calculate confidence based on tokens saved
        confidence = min(tokens_saved / original_tokens, 0.95) if original_tokens > 0 else 0
        
        suggestion = OptimizationSuggestion(
            original_message=message,
            optimized_message=optimized,
            tokens_saved=tokens_saved,
            optimization_type=optimization_type,
            confidence=confidence
        )
        
        # Store suggestion
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        cursor.execute('''
            INSERT INTO optimizations 
            (timestamp, original_message, optimized_message, tokens_saved, optimization_type, confidence)
            VALUES (?, ?, ?, ?, ?, ?)
        ''', (
            datetime.datetime.now().isoformat(),
            message[:1000],  # Truncate for storage
            optimized[:1000],
            tokens_saved,
            optimization_type,
            confidence
        ))
        
        conn.commit()
        conn.close()
        
        return suggestion
    
    async def suggest_conversation_split(self, conversation: str, max_tokens: int = 4000) -> List[str]:
        """Suggest optimal points to split a long conversation"""
        total_tokens = self.count_tokens(conversation)
        
        if total_tokens <= max_tokens:
            return [conversation]
        
        # Split by natural breaks
        paragraphs = conversation.split('\n\n')
        chunks = []
        current_chunk = ""
        
        for paragraph in paragraphs:
            paragraph_tokens = self.count_tokens(paragraph)
            current_tokens = self.count_tokens(current_chunk)
            
            if current_tokens + paragraph_tokens <= max_tokens:
                current_chunk += paragraph + "\n\n"
            else:
                if current_chunk:
                    chunks.append(current_chunk.strip())
                current_chunk = paragraph + "\n\n"
        
        if current_chunk:
            chunks.append(current_chunk.strip())
        
        return chunks
    
    async def get_usage_analytics(self, days: int = 7) -> Dict[str, Any]:
        """Get usage analytics for the specified period"""
        start_date = datetime.datetime.now() - datetime.timedelta(days=days)
        
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        # Daily usage stats
        cursor.execute('''
            SELECT DATE(timestamp) as date, 
                   COUNT(*) as messages,
                   SUM(total_tokens) as tokens
            FROM token_usage 
            WHERE timestamp > ?
            GROUP BY DATE(timestamp)
            ORDER BY date
        ''', (start_date.isoformat(),))
        
        daily_stats = cursor.fetchall()
        
        # Optimization stats
        cursor.execute('''
            SELECT optimization_type, 
                   COUNT(*) as count,
                   AVG(tokens_saved) as avg_saved,
                   SUM(tokens_saved) as total_saved
            FROM optimizations 
            WHERE timestamp > ?
            GROUP BY optimization_type
        ''', (start_date.isoformat(),))
        
        optimization_stats = cursor.fetchall()
        
        # Peak usage times
        cursor.execute('''
            SELECT strftime('%H', timestamp) as hour,
                   COUNT(*) as messages
            FROM token_usage 
            WHERE timestamp > ?
            GROUP BY strftime('%H', timestamp)
            ORDER BY messages DESC
        ''', (start_date.isoformat(),))
        
        peak_hours = cursor.fetchall()
        
        conn.close()
        
        return {
            'period_days': days,
            'daily_usage': [
                {
                    'date': row[0],
                    'messages': row[1],
                    'tokens': row[2]
                }
                for row in daily_stats
            ],
            'optimization_breakdown': [
                {
                    'type': row[0],
                    'count': row[1],
                    'avg_tokens_saved': round(row[2], 1),
                    'total_tokens_saved': row[3]
                }
                for row in optimization_stats
            ],
            'peak_usage_hours': [
                {
                    'hour': f"{row[0]}:00",
                    'messages': row[1]
                }
                for row in peak_hours[:5]
            ]
        }


# MCP Server Implementation
server = Server("smart-rate-limiter")
limiter = SmartRateLimiter()


@server.list_resources()
async def handle_list_resources() -> list[Resource]:
    """List available rate limiter resources"""
    return [
        Resource(
            uri=AnyUrl("limits://current-session"),
            name="Current Session",
            description="Current usage session information",
            mimeType="application/json"
        ),
        Resource(
            uri=AnyUrl("limits://usage-analytics"),
            name="Usage Analytics",
            description="Usage patterns and analytics",
            mimeType="application/json"
        ),
        Resource(
            uri=AnyUrl("limits://plan-limits"),
            name="Plan Limits",
            description="Current plan limits and restrictions",
            mimeType="application/json"
        )
    ]


@server.read_resource()
async def handle_read_resource(uri: AnyUrl) -> str:
    """Read rate limiter resources"""
    if str(uri) == "limits://current-session":
        if limiter.current_session:
            session_data = {
                'session_id': limiter.current_session.session_id,
                'start_time': limiter.current_session.start_time.isoformat(),
                'messages_sent': limiter.current_session.messages_sent,
                'tokens_used': limiter.current_session.tokens_used,
                'plan_type': limiter.current_session.plan_type.value
            }
        else:
            session_data = {'status': 'no_active_session'}
        
        return json.dumps(session_data, indent=2)
    
    elif str(uri) == "limits://usage-analytics":
        analytics = await limiter.get_usage_analytics(days=7)
        return json.dumps(analytics, indent=2)
    
    elif str(uri) == "limits://plan-limits":
        limits = limiter.get_current_limits()
        return json.dumps(limits, indent=2)
    
    raise ValueError(f"Unknown resource: {uri}")


@server.list_tools()
async def handle_list_tools() -> list[Tool]:
    """List available rate limiter tools"""
    return [
        Tool(
            name="start_session",
            description="Start a new usage tracking session",
            inputSchema={
                "type": "object",
                "properties": {
                    "plan_type": {
                        "type": "string",
                        "enum": ["free", "pro", "team", "enterprise"],
                        "description": "Claude plan type"
                    },
                    "account_id": {"type": "string", "description": "Account identifier (optional)"}
                },
                "required": ["plan_type"]
            }
        ),
        Tool(
            name="track_message",
            description="Track token usage for a message",
            inputSchema={
                "type": "object",
                "properties": {
                    "message": {"type": "string", "description": "Message content to track"},
                    "conversation_id": {"type": "string", "description": "Conversation identifier"},
                    "estimate_response": {"type": "boolean", "description": "Include estimated response tokens"}
                },
                "required": ["message"]
            }
        ),
        Tool(
            name="check_limits",
            description="Check current usage against limits",
            inputSchema={
                "type": "object",
                "properties": {}
            }
        ),
        Tool(
            name="optimize_message",
            description="Get suggestions to optimize message and reduce tokens",
            inputSchema={
                "type": "object",
                "properties": {
                    "message": {"type": "string", "description": "Message to optimize"}
                },
                "required": ["message"]
            }
        ),
        Tool(
            name="split_conversation",
            description="Suggest optimal points to split a long conversation",
            inputSchema={
                "type": "object",
                "properties": {
                    "conversation": {"type": "string", "description": "Full conversation text"},
                    "max_tokens": {"type": "integer", "description": "Maximum tokens per chunk (default: 4000)"}
                },
                "required": ["conversation"]
            }
        ),
        Tool(
            name="get_analytics",
            description="Get usage analytics and patterns",
            inputSchema={
                "type": "object",
                "properties": {
                    "days": {"type": "integer", "description": "Number of days to analyze (default: 7)"}
                }
            }
        ),
        Tool(
            name="count_tokens",
            description="Count tokens in a text",
            inputSchema={
                "type": "object",
                "properties": {
                    "text": {"type": "string", "description": "Text to count tokens for"}
                },
                "required": ["text"]
            }
        )
    ]


@server.call_tool()
async def handle_call_tool(name: str, arguments: dict) -> list[TextContent]:
    """Handle tool calls"""
    try:
        if name == "start_session":
            plan_type = PlanType(arguments["plan_type"])
            session_id = await limiter.start_session(
                plan_type=plan_type,
                account_id=arguments.get("account_id", "default")
            )
            return [TextContent(
                type="text",
                text=f"Started new session: {session_id} with plan: {plan_type.value}"
            )]
        
        elif name == "track_message":
            usage_info = await limiter.track_message(
                message=arguments["message"],
                conversation_id=arguments.get("conversation_id", ""),
                estimated_response=arguments.get("estimate_response", True)
            )
            return [TextContent(
                type="text",
                text=json.dumps(usage_info, indent=2)
            )]
        
        elif name == "check_limits":
            warnings = await limiter.check_limits()
            usage = {
                'hourly_usage': await limiter.get_hourly_usage(),
                'daily_usage': await limiter.get_daily_usage(),
                'current_limits': limiter.get_current_limits(),
                'warnings': warnings
            }
            return [TextContent(
                type="text",
                text=json.dumps(usage, indent=2)
            )]
        
        elif name == "optimize_message":
            suggestion = await limiter.optimize_message(arguments["message"])
            result = {
                'original_tokens': limiter.count_tokens(suggestion.original_message),
                'optimized_tokens': limiter.count_tokens(suggestion.optimized_message),
                'tokens_saved': suggestion.tokens_saved,
                'optimization_type': suggestion.optimization_type,
                'confidence': suggestion.confidence,
                'optimized_message': suggestion.optimized_message
            }
            return [TextContent(
                type="text",
                text=json.dumps(result, indent=2)
            )]
        
        elif name == "split_conversation":
            chunks = await limiter.suggest_conversation_split(
                conversation=arguments["conversation"],
                max_tokens=arguments.get("max_tokens", 4000)
            )
            result = {
                'total_chunks': len(chunks),
                'chunks': [
                    {
                        'chunk_number': i + 1,
                        'token_count': limiter.count_tokens(chunk),
                        'content': chunk[:200] + "..." if len(chunk) > 200 else chunk
                    }
                    for i, chunk in enumerate(chunks)
                ]
            }
            return [TextContent(
                type="text",
                text=json.dumps(result, indent=2)
            )]
        
        elif name == "get_analytics":
            analytics = await limiter.get_usage_analytics(
                days=arguments.get("days", 7)
            )
            return [TextContent(
                type="text",
                text=json.dumps(analytics, indent=2)
            )]
        
        elif name == "count_tokens":
            token_count = limiter.count_tokens(arguments["text"])
            return [TextContent(
                type="text",
                text=f"Token count: {token_count}"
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
                server_name="smart-rate-limiter",
                server_version="1.0.0",
                capabilities=server.get_capabilities(
                    notification_options=NotificationOptions(),
                    experimental_capabilities={}
                )
            )
        )


if __name__ == "__main__":
    asyncio.run(main())