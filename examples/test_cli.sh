#!/bin/bash
# MAVEN CLI Test Script
# Tests core CLI functionality

set -e  # Exit on error

echo "=== MAVEN CLI Test Script ==="
echo ""

# Colors for output
GREEN='\033[0;32m'
RED='\033[0;31m'
NC='\033[0m' # No Color

# Test 1: Check maven command exists
echo "Test 1: Checking maven command..."
if command -v maven &> /dev/null; then
    echo -e "${GREEN}✓ maven command found${NC}"
else
    echo -e "${RED}✗ maven command not found. Run: pip install -e .${NC}"
    exit 1
fi

# Test 2: Check help
echo ""
echo "Test 2: Checking help command..."
if maven project --help &> /dev/null; then
    echo -e "${GREEN}✓ Help command works${NC}"
else
    echo -e "${RED}✗ Help command failed${NC}"
    exit 1
fi

# Test 3: Check if MAVEN is configured
echo ""
echo "Test 3: Checking configuration..."
if [ -f ~/.maven_config/files_location.txt ]; then
    echo -e "${GREEN}✓ MAVEN directory configured${NC}"
    MAVEN_DIR=$(cat ~/.maven_config/files_location.txt)
    echo "  Maven directory: $MAVEN_DIR"
else
    echo -e "${RED}✗ MAVEN not configured. Run: maven init${NC}"
    echo "  Skipping tests that require configuration..."
    exit 0
fi

# Test 4: List projects
echo ""
echo "Test 4: Listing projects..."
if maven project list &> /dev/null; then
    echo -e "${GREEN}✓ Project list command works${NC}"
    maven project list
else
    echo -e "${RED}✗ Project list failed${NC}"
    exit 1
fi

# Test 5: Check core library imports
echo ""
echo "Test 5: Checking core library imports..."
if python3 -c "from maven.core import config, database, autofill, models" 2>/dev/null; then
    echo -e "${GREEN}✓ Core library imports successfully${NC}"
else
    echo -e "${RED}✗ Core library import failed${NC}"
    exit 1
fi

# Test 6: Check MCP server starts (without blocking)
echo ""
echo "Test 6: Checking MCP server..."
if timeout 2 maven mcp-server < /dev/null &> /dev/null || [ $? -eq 124 ]; then
    echo -e "${GREEN}✓ MCP server starts (timed out as expected)${NC}"
else
    echo -e "${RED}✗ MCP server failed to start${NC}"
    exit 1
fi

echo ""
echo -e "${GREEN}=== All tests passed! ===${NC}"
echo ""
echo "MAVEN is ready for:"
echo "  - Streamlit UI: maven"
echo "  - CLI commands: maven project --help"
echo "  - MCP server: maven mcp-server"
