"use client";
import { use } from "react";
import ChatWindow from "@/app/components/ChatWindow";

export default function ChatPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  return <ChatWindow conversationId={id} />;
}
