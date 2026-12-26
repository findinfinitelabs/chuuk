import { Routes, Route, Link, useLocation, Navigate, useNavigate } from 'react-router-dom'
import { useState, useEffect } from 'react'
import { AppShell, NavLink, Title, Group, MantineProvider, Burger, Menu, Button, Avatar, Text, Container, Alert } from '@mantine/core'
import { useDisclosure } from '@mantine/hooks'
import { Notifications } from '@mantine/notifications'
import { IconHome, IconSearch, IconBooks, IconDatabase, IconLanguage, IconPuzzle, IconMessages, IconPresentation, IconLogout, IconUser, IconLock, IconFileText, IconWorld, IconBrain, IconQuote, IconChecklist, IconAbc, IconBook, IconChartBar, IconHelp, IconCards } from '@tabler/icons-react'
import axios from 'axios'
import Home from './pages/Home'
import Lookup from './pages/Lookup'
import Publications from './pages/Publications'
import NewPublication from './pages/NewPublication'
import PublicationDetail from './pages/PublicationDetail'
import Database from './pages/Database'
import Translate from './pages/Translate'
import TranslationGame from './pages/TranslationGame'
import Grammar from './pages/Grammar'
import Sentences from './pages/Sentences'
import ArticleAnalysis from './pages/ArticleAnalysis'
import WolSearch from './pages/WolSearch'
import Verbs from './pages/Verbs'
import VerbLookup from './pages/VerbLookup'
import Compose from './pages/Compose'
import AdminUsers from './pages/AdminUsers'
import Usage from './pages/Usage'
import ReviewQueue from './pages/ReviewQueue'
import DefinitionReview from './pages/DefinitionReview'
import LanguageGenerator from './pages/LanguageGenerator'
import AITraining from './pages/AITraining'
import Login from './pages/Login'
import ResetAccess from './pages/ResetAccess'
import HeaderSearch from './components/HeaderSearch'
import Footer from './components/Footer'
import UpdateToast from './components/UpdateToast'
import WhatsNewOnUpdate from './components/WhatsNew'
import Conversation from './pages/Conversation'
import TalkBuilder from './pages/Talk'
import Scripture from './pages/Scripture'
import MyWords from './pages/MyWords'
import { PageTour } from './components/PageTour'
import { TOURS } from './components/tours'
import ReleaseNotes from './pages/ReleaseNotes'
import { chuukTheme } from './theme'
import { UserContext } from './contexts/UserContext'
import './App.css'

interface User {
  email: string
  name: string
  role: string
}

interface LoginSuccessPayload {
  user: User
  permissions: string[]
}

// Access denied component
// The left menu: pages that do similar work sit together, and both the
// sections and the pages inside them are in alphabetical order.
type NavItem = { label: string; to: string; permission: string; Icon: typeof IconHome }
const NAV_SECTIONS: { title: string; items: NavItem[] }[] = [
  {
    title: 'Analysis',
    items: [
      { label: 'Article Analysis', to: '/article-analysis', permission: 'sentences', Icon: IconWorld },
      { label: 'Sentence Analysis', to: '/sentences', permission: 'sentences', Icon: IconFileText },
      { label: 'Translation Game', to: '/game', permission: 'game', Icon: IconPuzzle },
      { label: 'Watchtower Library', to: '/wol-search', permission: 'lookup', Icon: IconQuote },
    ],
  },
  {
    title: 'Learning',
    items: [
      { label: 'My Words', to: '/my-words', permission: 'lookup', Icon: IconCards },
    ],
  },
  {
    title: 'Ministry',
    items: [
      { label: 'Conversation Builder', to: '/conversation', permission: 'sentences', Icon: IconMessages },
      { label: 'Talk Builder', to: '/talks', permission: 'sentences', Icon: IconPresentation },
    ],
  },
  {
    title: 'Search',
    items: [
      { label: 'AI Translation', to: '/translate', permission: 'translate', Icon: IconLanguage },
      { label: 'Scripture Lookup', to: '/scripture', permission: 'lookup', Icon: IconBook },
      { label: 'Verb Lookup', to: '/verb-lookup', permission: 'sentences', Icon: IconAbc },
      { label: 'Word Lookup', to: '/lookup', permission: 'lookup', Icon: IconSearch },
    ],
  },
  {
    title: 'Utilities',
    items: [
      { label: 'AI Training', to: '/ai-training', permission: 'ai_training', Icon: IconBrain },
      { label: 'Database', to: '/database', permission: 'database', Icon: IconDatabase },
      { label: 'Definition Review', to: '/definitions', permission: 'definitions', Icon: IconChecklist },
      { label: 'Language Generator', to: '/generator', permission: 'generator', Icon: IconPuzzle },
      { label: 'Publications', to: '/publications', permission: 'publications', Icon: IconBooks },
      { label: 'Translation Review', to: '/admin/reviews', permission: 'reviews', Icon: IconChecklist },
      { label: 'Usage', to: '/admin/usage', permission: 'usage', Icon: IconChartBar },
      { label: 'Users', to: '/admin/users', permission: 'admin_users', Icon: IconUser },
    ],
  },
]

function AccessDenied() {
  return (
    <Container size="sm" py="xl">
      <Alert icon={<IconLock size={16} />} title="Access Denied" color="red">
        You don't have permission to access this page. Please contact an administrator if you believe this is an error.
      </Alert>
    </Container>
  )
}

function App() {
  const location = useLocation()
  const navigate = useNavigate()
  const [navOpened, { toggle: toggleNav }] = useDisclosure()
  const [isAuthenticated, setIsAuthenticated] = useState<boolean | null>(null)
  const [user, setUser] = useState<User | null>(null)
  const [permissions, setPermissions] = useState<string[]>([])
  const [showHighlights, setShowHighlights] = useState(false)
  
  // Show highlights on home page, hide after interaction
  useEffect(() => {
    if (location.pathname === '/') {
      setShowHighlights(true)
      // Auto-hide after 5 seconds
      const timer = setTimeout(() => setShowHighlights(false), 5000)
      return () => clearTimeout(timer)
    } else {
      setShowHighlights(false)
    }
  }, [location.pathname])
  
  // Track page access for activity monitoring
  useEffect(() => {
    if (isAuthenticated && location.pathname) {
      // Don't track login page or API routes
      if (location.pathname !== '/login' && !location.pathname.startsWith('/api')) {
        axios.post('/api/auth/track-page', { page: location.pathname }).catch(() => {
          // Silently ignore tracking errors
        })
      }
    }
  }, [location.pathname, isAuthenticated])
  
  // Check authentication status on mount
  useEffect(() => {
    checkAuthStatus()
    
    // Check for error params from magic link
    const params = new URLSearchParams(window.location.search)
    const error = params.get('error')
    if (error) {
      // Could show notification here
      console.log('Auth error:', error)
      navigate('/', { replace: true })
    }
  }, [])
  
  const checkAuthStatus = async () => {
    try {
      const response = await axios.get('/api/auth/status')
      if (response.data.authenticated) {
        setIsAuthenticated(true)
        setUser(response.data.user)
        setPermissions(response.data.permissions || [])
      } else {
        setIsAuthenticated(false)
        setUser(null)
        setPermissions([])
        // Check if session was invalidated (logged in elsewhere)
        if (response.data.error) {
          console.log('Session invalidated:', response.data.error)
        }
      }
    } catch {
      setIsAuthenticated(false)
      setUser(null)
      setPermissions([])
    }
  }
  
  const hasPermission = (permission: string) => permissions.includes(permission)
  // Asked for from the header: on which visit to a page, and how many times (each press opens it afresh).
  const [guide, setGuide] = useState({ at: '', n: 0 })
  
  const handleLoginSuccess = ({ user: nextUser, permissions: nextPermissions }: LoginSuccessPayload) => {
    setIsAuthenticated(true)
    setUser(nextUser)
    setPermissions(nextPermissions)
    navigate('/')
  }
  
  const handleLogout = async () => {
    try {
      await axios.post('/api/auth/logout')
      setIsAuthenticated(false)
      setUser(null)
    } catch (error) {
      console.error('Logout failed:', error)
    }
  }
  
  // Show loading while checking auth
  if (isAuthenticated === null) {
    return (
      <MantineProvider theme={chuukTheme}>
        <div style={{ 
          minHeight: '100vh', 
          display: 'flex', 
          alignItems: 'center', 
          justifyContent: 'center',
          background: '#1a1b1e'
        }}>
          <Text c="white">Loading...</Text>
        </div>
      </MantineProvider>
    )
  }
  
  // The link in a reset email opens here, signed in or not
  if (window.location.pathname.startsWith('/reset-access/')) {
    return (
      <MantineProvider theme={chuukTheme}>
        <Notifications />
        <ResetAccess />
      </MantineProvider>
    )
  }

  // Show login page if not authenticated
  if (!isAuthenticated) {
    return (
      <MantineProvider theme={chuukTheme}>
        <Notifications />
        <Login onLoginSuccess={handleLoginSuccess} />
      </MantineProvider>
    )
  }
  
  return (
    <MantineProvider theme={chuukTheme}>
      <Notifications />
      <UpdateToast />
      <WhatsNewOnUpdate />
      <AppShell
        padding="md"
        navbar={{
          width: 300,
          breakpoint: 'sm',
          collapsed: { mobile: !navOpened, desktop: !navOpened },
        }}
        header={{
          height: 70,
        }}
        classNames={{
          header: 'app-header',
          navbar: 'app-navbar'
        }}
      >
        <AppShell.Navbar p="md" data-tour="nav">
          <AppShell.Section grow>
            {hasPermission('home') && (
              <NavLink
                label="Home"
                leftSection={<IconHome size="1.2rem" />}
                component={Link}
                to="/"
                active={location.pathname === '/'}
                className="nav-link"
                onClick={() => { toggleNav(); setShowHighlights(false); }}
              />
            )}
            {NAV_SECTIONS.map((section) => {
              const items = section.items.filter((item) => hasPermission(item.permission))
              if (!items.length) return null
              return (
                <div key={section.title} role="group" aria-label={section.title}>
                  <Text className="nav-section-title">{section.title}</Text>
                  {items.map(({ label, to, Icon }) => (
                    <NavLink
                      key={to}
                      label={label}
                      leftSection={<Icon size="1.2rem" />}
                      component={Link}
                      to={to}
                      active={location.pathname === to}
                      className="nav-link"
                      onClick={toggleNav}
                    />
                  ))}
                </div>
              )
            })}
          </AppShell.Section>
        </AppShell.Navbar>

        <AppShell.Header p="md">
          <Group justify="space-between" h="100%" wrap="nowrap">
            <Group wrap="nowrap" gap="sm">
              <Burger
                opened={navOpened}
                onClick={() => { toggleNav(); setShowHighlights(false); }}
                size="sm"
                color="white"
                className={showHighlights ? 'highlight-burger' : ''}
              />
              <Title order={1} className="app-title" visibleFrom="sm">Chuuk Dictionary AI Copilot</Title>
              <Title order={1} className="app-title" hiddenFrom="sm">Chuuk AI</Title>
            </Group>
            <Group wrap="nowrap" gap="sm">
              <HeaderSearch
                onFocus={() => setShowHighlights(false)}
                className={showHighlights ? 'highlight-element' : ''}
              />
              {TOURS[location.pathname] && (
                <Button
                  data-tour="help"
                  variant="subtle"
                  color="gray"
                  px="xs"
                  aria-label="How to use this page"
                  leftSection={<IconHelp size={20} color="white" />}
                  onClick={() => setGuide((g) => ({ at: location.key, n: g.n + 1 }))}
                >
                  <Text size="sm" c="white" visibleFrom="lg">How to use this page</Text>
                </Button>
              )}
              <Menu shadow="md" width={200}>
                <Menu.Target>
                  <Button variant="subtle" color="gray" px="xs" leftSection={<Avatar size="sm" color="blue"><IconUser size={16} /></Avatar>}>
                    <Text size="sm" c="white" visibleFrom="md">{user?.name || 'User'}</Text>
                  </Button>
                </Menu.Target>
                <Menu.Dropdown>
                  <Menu.Label>{user?.email}</Menu.Label>
                  <Menu.Divider />
                  <Menu.Item 
                    leftSection={<IconLogout size={14} />}
                    onClick={handleLogout}
                    color="red"
                  >
                    Logout
                  </Menu.Item>
                </Menu.Dropdown>
              </Menu>
            </Group>
          </Group>
        </AppShell.Header>

        <PageTour key={`${location.pathname}:${guide.n}`} path={location.pathname} start={guide.n > 0 && guide.at === location.key} />
        <AppShell.Main bg="gray.0">
          <UserContext.Provider value={{ email: user?.email || null, name: user?.name || null, role: user?.role || null }}>
            <Routes>
              <Route path="/" element={hasPermission('home') ? <Home /> : <AccessDenied />} />
              <Route path="/lookup" element={hasPermission('lookup') ? <Lookup /> : <AccessDenied />} />
              <Route path="/sentences" element={hasPermission('sentences') ? <Sentences /> : <AccessDenied />} />
              <Route path="/article-analysis" element={hasPermission('sentences') ? <ArticleAnalysis /> : <AccessDenied />} />
              <Route path="/verbs" element={hasPermission('sentences') ? <Verbs /> : <AccessDenied />} />
              <Route path="/verb-lookup" element={hasPermission('sentences') ? <VerbLookup /> : <AccessDenied />} />
              <Route path="/my-words" element={hasPermission('lookup') ? <MyWords /> : <AccessDenied />} />
              <Route path="/scripture" element={hasPermission('lookup') ? <Scripture /> : <AccessDenied />} />
              <Route path="/wol-search" element={hasPermission('lookup') ? <WolSearch /> : <AccessDenied />} />
              <Route path="/translate" element={hasPermission('translate') ? <Translate /> : <AccessDenied />} />
              <Route path="/database" element={hasPermission('database') ? <Database /> : <AccessDenied />} />
              <Route path="/publications" element={hasPermission('publications') ? <Publications /> : <AccessDenied />} />
              <Route path="/publications/new" element={hasPermission('new_publication') ? <NewPublication /> : <AccessDenied />} />
              <Route path="/publications/:id" element={hasPermission('publications') ? <PublicationDetail /> : <AccessDenied />} />
              <Route path="/game" element={hasPermission('game') ? <TranslationGame /> : <AccessDenied />} />
              <Route path="/grammar" element={hasPermission('grammar') ? <Grammar /> : <AccessDenied />} />
              <Route path="/compose" element={hasPermission('grammar') ? <Compose /> : <AccessDenied />} />
              <Route path="/admin/users" element={hasPermission('admin_users') ? <AdminUsers /> : <AccessDenied />} />
              <Route path="/admin/usage" element={hasPermission('usage') ? <Usage /> : <AccessDenied />} />
              <Route path="/admin/reviews" element={hasPermission('reviews') ? <ReviewQueue /> : <AccessDenied />} />
              <Route path="/generator" element={hasPermission('generator') ? <LanguageGenerator /> : <AccessDenied />} />
              <Route path="/definitions" element={hasPermission('definitions') ? <DefinitionReview /> : <AccessDenied />} />
              <Route path="/ai-training" element={hasPermission('ai_training') ? <AITraining /> : <AccessDenied />} />
              <Route path="/conversation" element={hasPermission('sentences') ? <Conversation /> : <AccessDenied />} />
              <Route path="/talks" element={hasPermission('sentences') ? <TalkBuilder /> : <AccessDenied />} />
              <Route path="/release-notes" element={<ReleaseNotes />} />
              <Route path="*" element={<Navigate to="/" replace />} />
            </Routes>
          </UserContext.Provider>
          <Footer />
        </AppShell.Main>
      </AppShell>
    </MantineProvider>
  )
}

export default App
