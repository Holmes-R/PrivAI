import { Routes, Route, Navigate } from 'react-router-dom'

// Placeholder components - will implement in stages
const Login = () => <div>Login Page</div>
const Dashboard = () => <div>Dashboard</div>
const NotFound = () => <div>404 Not Found</div>

function App() {
  return (
    <Routes>
      <Route path="/" element={<Navigate to="/dashboard" replace />} />
      <Route path="/login" element={<Login />} />
      <Route path="/dashboard" element={<Dashboard />} />
      <Route path="*" element={<NotFound />} />
    </Routes>
  )
}

export default App
