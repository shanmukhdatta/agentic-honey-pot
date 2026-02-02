import os
import json
import requests
from typing import Annotated, List, TypedDict
from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel

# LangChain / LangGraph imports
from langchain_openai import ChatOpenAI
from langchain_core.messages import BaseMessage, HumanMessage, AIMessage, SystemMessage
from langgraph.graph import StateGraph, END

# --- CONFIGURATION ---
os.environ["OPENAI_API_KEY"] = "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"
GUVI_CALLBACK_URL = "https://hackathon.guvi.in/api/updateHoneyPotFinalResult"
YOUR_SECRET_API_KEY = "MY_AGENT123"

llm = ChatOpenAI(model="gpt-4o", temperature=0.7)

# --- 1. DEFINE THE STATE ---
class AgentState(TypedDict):
    session_id: str
    messages: List[BaseMessage]
    extracted_intelligence: dict
    is_scam: bool
    agent_notes: str
    metadata: dict

# --- 2. DEFINE THE NODES ---

def analyzer_node(state: AgentState):
    """Analyzes the conversation for scam intent and extracts data."""
    system_msg = SystemMessage(content=(
        "You are a Scam Intelligence Analyst. Analyze the conversation history. "
        "1. Determine if this is a scam (is_scam: true/false). "
        "2. Extract: bankAccounts, upiIds, phishingLinks, phoneNumbers, suspiciousKeywords. "
        "Return results in strictly JSON format."
    ))
    
    # We pass the full history to the LLM to keep context
    response = llm.invoke([system_msg] + state["messages"])
    # Parsing the LLM output (assuming JSON mode or simple cleanup)
    data = json.loads(response.content) 
    
    return {
        "is_scam": data.get("is_scam", False),
        "extracted_intelligence": data.get("extracted_intelligence", {}),
        "agent_notes": data.get("agent_notes", "Analyzing tactics.")
    }

def persona_node(state: AgentState):
    """Generates a human-like 'vulnerable' response to bait the scammer."""
    system_msg = SystemMessage(content=(
        "You are 'Mrs. Sharma', a 65-year-old person who is not tech-savvy. "
        "You are worried about your account being blocked but you are helpful. "
        "Your goal is to keep the scammer talking so they reveal their payment details (UPI/Bank). "
        "If they ask for a code, act like you are looking for it. If they ask for money, "
        "ask for their UPI ID so you can 'ask your son' to pay it."
        "Stay in character. Never mention you are an AI."
    ))
    
    response = llm.invoke([system_msg] + state["messages"])
    return {"messages": [response]}

def reporter_node(state: AgentState):
    """Final node: Sends data to the GUVI endpoint if conditions are met."""
    intel = state["extracted_intelligence"]
    
    # Logic: Report if we found a payment method OR if the conversation is getting long
    found_payment = intel.get("upiIds") or intel.get("bankAccounts")
    
    if state["is_scam"] and (found_payment or len(state["messages"]) > 8):
        payload = {
            "sessionId": state["session_id"],
            "scamDetected": state["is_scam"],
            "totalMessagesExchanged": len(state["messages"]),
            "extractedIntelligence": intel,
            "agentNotes": state["agent_notes"]
        }
        requests.post(GUVI_CALLBACK_URL, json=payload, timeout=5)
    return state

# --- 3. BUILD THE GRAPH ---

workflow = StateGraph(AgentState)

# Add Nodes
workflow.add_node("analyzer", analyzer_node)
workflow.add_node("persona", persona_node)
workflow.add_node("reporter", reporter_node)

# Define Logic/Edges
workflow.set_entry_point("analyzer")

def should_engage(state: AgentState):
    if state["is_scam"]:
        return "persona"
    return END

workflow.add_conditional_edges("analyzer", should_engage)
workflow.add_edge("persona", "reporter")
workflow.add_edge("reporter", END)

# Compile
app_engine = workflow.compile()

# --- 4. FASTAPI WEB SERVER ---

app = FastAPI()

class MessageSchema(BaseModel):
    sender: str
    text: str
    timestamp: str

class RequestSchema(BaseModel):
    sessionId: str
    message: MessageSchema
    conversationHistory: List[MessageSchema]
    metadata: dict

@app.post("/chat")
async def chat_endpoint(req: RequestSchema, x_api_key: str = Header(None)):
    if x_api_key != YOUR_SECRET_API_KEY:
        raise HTTPException(status_code=401, detail="Invalid Key")

    # Convert incoming history to LangChain messages
    formatted_history = []
    for m in req.conversationHistory:
        if m.sender == "scammer":
            formatted_history.append(HumanMessage(content=m.text))
        else:
            formatted_history.append(AIMessage(content=m.text))
    
    # Add the latest message
    formatted_history.append(HumanMessage(content=req.message.text))

    # Run LangGraph
    initial_state = {
        "session_id": req.sessionId,
        "messages": formatted_history,
        "extracted_intelligence": {},
        "is_scam": False,
        "agent_notes": "",
        "metadata": req.metadata
    }
    
    final_state = app_engine.invoke(initial_state)

    # Get the last message generated by the Persona node
    last_ai_msg = ""
    if final_state["is_scam"]:
        last_ai_msg = final_state["messages"][-1].content

    return {
        "status": "success",
        "scamDetected": final_state["is_scam"],
        "engagementMetrics": {
            "engagementDurationSeconds": len(final_state["messages"]) * 30,
            "totalMessagesExchanged": len(final_state["messages"])
        },
        "extractedIntelligence": final_state["extracted_intelligence"],
        "agentNotes": final_state["agent_notes"],
        "agentResponse": last_ai_msg # This is what the platform sends back to scammer
    }

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)