import { useSearchParams } from 'react-router'
import FeedSettings from '../components/Settings/FeedSettings'
import CategorySettings from '../components/Settings/CategorySettings'
import LLMSettings from '../components/Settings/LLMSettings'
import AppSettings from '../components/Settings/AppSettings'
import LearnedSettings from '../components/Settings/LearnedSettings'
import UserSettings from '../components/Settings/UserSettings'
import PageHeader from '../components/Layout/PageHeader'
import { useAuth } from '../contexts/AuthContext'

type Tab = 'feeds' | 'categories' | 'llm' | 'app' | 'learned' | 'users'

const TABS: { id: Tab; label: string; adminOnly?: boolean }[] = [
  { id: 'feeds', label: 'RSS Feeds' },
  { id: 'categories', label: 'Categories' },
  { id: 'llm', label: 'AI Settings' },
  { id: 'app', label: 'Appearance' },
  { id: 'learned', label: 'What Curio learned' },
  { id: 'users', label: 'Users', adminOnly: true },
]

export default function SettingsPage() {
  const [searchParams, setSearchParams] = useSearchParams()
  const { user } = useAuth()
  const isAdmin = Boolean(user?.is_admin)
  const tabs = TABS.filter((tab) => !tab.adminOnly || isAdmin)
  // A tab can be linked to directly, e.g. /settings?tab=learned
  const activeTab: Tab =
    tabs.find((tab) => tab.id === searchParams.get('tab'))?.id ?? 'feeds'

  const openTab = (tab: Tab) => {
    setSearchParams(tab === 'feeds' ? {} : { tab }, { replace: true })
  }

  return (
    <div>
      <PageHeader
        title="Settings"
        subtitle="Configure your RSS feeds, categories, and AI preferences"
      />

      {/* Tabs */}
      <div className="border-b border-newspaper-300 mb-6">
        <div className="flex gap-4 overflow-x-auto">
          {tabs.map((tab) => (
            <button
              key={tab.id}
              onClick={() => openTab(tab.id)}
              aria-current={activeTab === tab.id ? 'page' : undefined}
              className={`px-4 py-2 font-semibold transition-colors border-b-2 whitespace-nowrap ${
                activeTab === tab.id
                  ? 'border-newspaper-900 text-newspaper-900'
                  : 'border-transparent text-newspaper-600 hover:text-newspaper-900'
              }`}
            >
              {tab.label}
            </button>
          ))}
        </div>
      </div>

      {/* Tab Content */}
      <div>
        {activeTab === 'feeds' && <FeedSettings />}
        {activeTab === 'categories' && <CategorySettings />}
        {activeTab === 'llm' && <LLMSettings />}
        {activeTab === 'app' && <AppSettings />}
        {activeTab === 'learned' && <LearnedSettings />}
        {activeTab === 'users' && isAdmin && <UserSettings />}
      </div>
    </div>
  )
}
