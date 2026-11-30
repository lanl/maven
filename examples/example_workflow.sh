#!/bin/bash
# MAVEN CLI Complete Workflow Example
#
# This script demonstrates a complete metadata collection workflow using MAVEN CLI commands:
# 1. Initialize MAVEN configuration
# 2. Create a new project with context file
# 3. Run autofill to populate metadata
# 4. Review and update datasheet fields
# 5. Extract Tier 1 Genesis DC metadata
# 6. Check project status
#
# Usage:
#   ./example_workflow.sh [context_file.pdf]
#
# If no context file is provided, the script will create a project without context.

set -e  # Exit on error

# Colors for output
GREEN='\033[0;32m'
BLUE='\033[0;34m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
NC='\033[0m' # No Color

echo "========================================"
echo "  MAVEN CLI Complete Workflow Example"
echo "========================================"
echo ""

# Check if maven command exists
if ! command -v maven &> /dev/null; then
    echo -e "${RED}✗ maven command not found${NC}"
    echo "  Install MAVEN first: pip install -e ."
    exit 1
fi

# Parse arguments
CONTEXT_FILE=""
if [ $# -gt 0 ]; then
    CONTEXT_FILE="$1"
    if [ ! -f "$CONTEXT_FILE" ]; then
        echo -e "${RED}✗ Context file not found: $CONTEXT_FILE${NC}"
        exit 1
    fi
    echo -e "${GREEN}✓ Using context file: $CONTEXT_FILE${NC}"
else
    echo -e "${YELLOW}⚠ No context file provided (optional)${NC}"
fi
echo ""

# ============================================================================
# Step 1: Check/Initialize MAVEN Configuration
# ============================================================================
echo -e "${BLUE}Step 1: Checking MAVEN Configuration${NC}"
echo "------------------------------------"

if [ ! -f ~/.maven_config/files_location.txt ]; then
    echo "MAVEN not configured. Running initialization..."
    echo ""
    echo "Please provide the following configuration:"
    echo ""

    # Interactive initialization
    maven init

    echo ""
    echo -e "${GREEN}✓ MAVEN initialized${NC}"
else
    MAVEN_DIR=$(cat ~/.maven_config/files_location.txt)
    echo -e "${GREEN}✓ MAVEN already configured${NC}"
    echo "  Maven directory: $MAVEN_DIR"
fi
echo ""

# ============================================================================
# Step 2: Create New Project
# ============================================================================
echo -e "${BLUE}Step 2: Creating New Project${NC}"
echo "------------------------------------"

# Project details based on the user's example
PROJECT_TITLE="das_test_$(date +%s)"  # Add timestamp to avoid conflicts
PROJECT_LONG_TITLE="DAS Permeability Testing"
PROJECT_DESCRIPTION="Distributed Acoustic Sensing to estimate the permeability of rock formations in laboratory conditions. This project uses optical fiber wrapped around a bead-filled pipe to measure pressure drop and flow velocity, enabling remote permeability estimation through machine learning analysis of DAS measurements."

# Build create command
CREATE_CMD="maven project create \
    --title \"$PROJECT_TITLE\" \
    --long-title \"$PROJECT_LONG_TITLE\" \
    --description \"$PROJECT_DESCRIPTION\""

# Add context file if provided
if [ -n "$CONTEXT_FILE" ]; then
    CREATE_CMD="$CREATE_CMD --context-file \"$CONTEXT_FILE\""
fi

# Create project and capture output
echo "Creating project..."
PROJECT_OUTPUT=$(eval $CREATE_CMD)
echo "$PROJECT_OUTPUT"

# Extract project ID from output (format: "✓ Project created with ID: 123")
PROJECT_ID=$(echo "$PROJECT_OUTPUT" | grep "Project created with ID:" | grep -oE '[0-9]+')

if [ -z "$PROJECT_ID" ]; then
    echo -e "${RED}✗ Failed to extract project ID${NC}"
    exit 1
fi

echo ""
echo -e "${GREEN}✓ Project created successfully${NC}"
echo "  Project ID: $PROJECT_ID"
echo "  Title: $PROJECT_TITLE"
echo ""

# ============================================================================
# Step 3: Run Autofill
# ============================================================================
echo -e "${BLUE}Step 3: Running URSA Autofill${NC}"
echo "------------------------------------"
echo "Running autofill in non-interactive mode (skip clarifications)..."
echo ""

maven autofill run $PROJECT_ID --non-interactive

echo ""
echo -e "${GREEN}✓ Autofill complete${NC}"
echo ""

# ============================================================================
# Step 4: Review and Update Datasheet
# ============================================================================
echo -e "${BLUE}Step 4: Reviewing Datasheet${NC}"
echo "------------------------------------"

# Get some key fields
echo "Current datasheet values:"
echo ""
echo "  Project Name:"
maven datasheet get $PROJECT_ID --field project_name | sed 's/^/    /'
echo ""
echo "  Description:"
maven datasheet get $PROJECT_ID --field project_description | sed 's/^/    /' | head -5
echo ""

# Example: Update a field (uncomment to use)
# echo "Updating classification field..."
# maven datasheet update $PROJECT_ID --field classification="Unclassified"
# echo -e "${GREEN}✓ Field updated${NC}"
# echo ""

# ============================================================================
# Step 5: Extract Tier 1 Genesis DC Metadata
# ============================================================================
echo -e "${BLUE}Step 5: Extracting Tier 1 Metadata${NC}"
echo "------------------------------------"
echo "Extracting Genesis DC YAML and Markdown datacards..."
echo ""

maven tier1 extract $PROJECT_ID

echo ""
echo -e "${GREEN}✓ Tier 1 extraction complete${NC}"
echo ""

# Show sample of YAML output
echo "Sample YAML output (first 10 fields):"
maven tier1 get $PROJECT_ID --format yaml 2>/dev/null | head -20 | sed 's/^/  /'
echo ""

# ============================================================================
# Step 6: Check Project Status
# ============================================================================
echo -e "${BLUE}Step 6: Checking Project Status${NC}"
echo "------------------------------------"

maven project status $PROJECT_ID

echo ""

# ============================================================================
# Step 7: List All Projects
# ============================================================================
echo -e "${BLUE}Step 7: Listing All Projects${NC}"
echo "------------------------------------"

maven project list

echo ""

# ============================================================================
# Summary
# ============================================================================
echo "========================================"
echo "  Workflow Complete!"
echo "========================================"
echo ""
echo "What was done:"
echo "  1. ✓ Initialized/verified MAVEN configuration"
echo "  2. ✓ Created project with ID: $PROJECT_ID"
echo "  3. ✓ Ran URSA autofill (non-interactive mode)"
echo "  4. ✓ Reviewed datasheet fields"
echo "  5. ✓ Extracted Tier 1 Genesis DC metadata"
echo "  6. ✓ Verified project status"
echo ""
echo "Next steps:"
echo "  - View datasheet: maven datasheet get $PROJECT_ID --format yaml"
echo "  - Update fields: maven datasheet update $PROJECT_ID --field <field>=<value>"
echo "  - Get Tier 1 YAML: maven tier1 get $PROJECT_ID --format yaml"
echo "  - Get Tier 1 Markdown: maven tier1 get $PROJECT_ID --format markdown"
echo "  - Setup HPC: maven hpc setup $PROJECT_ID --config-file hpc_config.json"
echo "  - Move to HPC: maven hpc move $PROJECT_ID --non-interactive"
echo ""
echo "Or launch the UI for interactive workflow:"
echo "  maven"
echo ""
