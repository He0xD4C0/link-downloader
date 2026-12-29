"""本机自制素材、官方 MCP 客户端的端到端验收。"""
import os

# 所有 AI 助手测试都在隔离沙箱里运行：macOS 上不碰真实钥匙串，也不落明文。
os.environ.setdefault('VD_TEST_SANDBOX', '1')
