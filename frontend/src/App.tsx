import { Navigate, Route, Routes, useLocation } from 'react-router-dom'
import { AppShell } from './components/AppShell'
import { LoadingPage } from './components/ui'
import { useMe, useOrganizations } from './hooks/useSession'
import { LoginPage, RegisterPage } from './pages/AuthPages'
import {
  CustomerDetailPage,
  CustomersPage,
} from './pages/CustomersPage'
import {
  CaseDetailPage,
  CasesPage,
} from './pages/CasesPage'
import { DashboardPage } from './pages/DashboardPage'
import {
  KnowledgeDetailPage,
  KnowledgePage,
} from './pages/KnowledgePage'
import { NotFoundPage } from './pages/NotFoundPage'
import {
  ProductDetailPage,
  ProductsPage,
} from './pages/ProductsPage'

function ProtectedLayout() {
  const me = useMe()
  const location = useLocation()

  if (me.isLoading) {
    return <LoadingPage label="Checking session" />
  }
  if (me.isError || !me.data) {
    return (
      <Navigate
        to="/login"
        replace
        state={{ from: location.pathname }}
      />
    )
  }
  return <AppShell me={me.data} />
}

function WorkspaceHome() {
  const organizations = useOrganizations()
  if (organizations.isLoading) {
    return <LoadingPage />
  }
  const first = organizations.data?.[0]
  if (!first) {
    return null
  }
  return <Navigate to={`/orgs/${first.id}`} replace />
}

function App() {
  return (
    <Routes>
      <Route path="/login" element={<LoginPage />} />
      <Route path="/register" element={<RegisterPage />} />
      <Route element={<ProtectedLayout />}>
        <Route path="/" element={<WorkspaceHome />} />
        <Route path="/orgs/:orgId" element={<DashboardPage />} />
        <Route path="/orgs/:orgId/products" element={<ProductsPage />} />
        <Route
          path="/orgs/:orgId/products/:productId"
          element={<ProductDetailPage />}
        />
        <Route path="/orgs/:orgId/customers" element={<CustomersPage />} />
        <Route
          path="/orgs/:orgId/customers/:customerId"
          element={<CustomerDetailPage />}
        />
        <Route path="/orgs/:orgId/cases" element={<CasesPage />} />
        <Route
          path="/orgs/:orgId/cases/:caseId"
          element={<CaseDetailPage />}
        />
        <Route path="/orgs/:orgId/knowledge" element={<KnowledgePage />} />
        <Route
          path="/orgs/:orgId/knowledge/:documentId"
          element={<KnowledgeDetailPage />}
        />
        <Route path="*" element={<NotFoundPage />} />
      </Route>
    </Routes>
  )
}

export default App
