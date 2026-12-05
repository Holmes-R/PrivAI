import { Link } from 'react-router-dom'
import { EmptyState } from '../components/ui'

export function NotFoundPage() {
  return (
    <div className="page">
      <EmptyState
        title="Page not found"
        description="The page you requested does not exist or you do not have access to it."
        action={<Link to="/">Go to your workspace</Link>}
      />
    </div>
  )
}
