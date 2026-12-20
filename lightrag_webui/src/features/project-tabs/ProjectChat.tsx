import { useParams } from 'react-router-dom'
import { ChatInterface } from '@/features/chat'
import { useProjectStore } from '@/stores'

export default function ProjectChat() {
  const { projectId } = useParams()
  const currentId = useProjectStore(state => state.currentProject?.project_id)
  return currentId === projectId ? <ChatInterface /> : null
}
