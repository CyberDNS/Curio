import { useCallback, useEffect, useRef, useState } from 'react'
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

const FADE = 'pointer-events-none absolute inset-y-0 w-12 from-newspaper-50 to-transparent'

/** One scrolling row of tabs; fades show which side has more, the active tab is kept in view */
function TabRow({
  tabs,
  activeTab,
  onSelect,
}: {
  tabs: { id: Tab; label: string }[]
  activeTab: Tab
  onSelect: (tab: Tab) => void
}) {
  const row = useRef<HTMLDivElement>(null)
  const firstScroll = useRef(true)
  const [more, setMore] = useState({ left: false, right: false })

  const measure = useCallback(() => {
    const el = row.current
    if (!el) return
    const left = el.scrollLeft > 1
    const right = el.scrollLeft + el.clientWidth < el.scrollWidth - 1
    setMore((m) => (m.left === left && m.right === right ? m : { left, right }))
  }, [])

  // Keep the active tab fully visible. Only the row scrolls, never the page.
  useEffect(() => {
    const el = row.current
    const tab = el?.querySelector<HTMLElement>('[aria-current="page"]')
    if (el && tab) {
      const max = Math.max(0, el.scrollWidth - el.clientWidth)
      const left = Math.min(
        max,
        Math.max(0, tab.offsetLeft - (el.clientWidth - tab.offsetWidth) / 2)
      )
      const reduced = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
      const behavior = reduced || firstScroll.current ? 'auto' : 'smooth'
      firstScroll.current = false
      if (typeof el.scrollTo === 'function') el.scrollTo({ left, behavior })
      else el.scrollLeft = left
    }
    measure()
  }, [activeTab, tabs, measure])

  useEffect(() => {
    const el = row.current
    window.addEventListener('resize', measure)
    const observer = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(measure)
    if (el) observer?.observe(el)
    return () => {
      window.removeEventListener('resize', measure)
      observer?.disconnect()
    }
  }, [measure])

  return (
    <div className="border-b border-newspaper-300 mb-6 relative">
      <div ref={row} onScroll={measure} className="relative flex gap-4 overflow-x-auto">
        {tabs.map((tab) => (
          <button
            key={tab.id}
            onClick={() => onSelect(tab.id)}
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
      {more.left && <div data-testid="tabs-fade-left" className={`${FADE} left-0 bg-linear-to-r`} />}
      {more.right && <div data-testid="tabs-fade-right" className={`${FADE} right-0 bg-linear-to-l`} />}
    </div>
  )
}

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

      <TabRow tabs={tabs} activeTab={activeTab} onSelect={openTab} />

      {/* Tab Content */}
      <div>
        {activeTab === 'feeds' && <FeedSettings />}
        {activeTab === 'categories' && <CategorySettings />}
        {activeTab === 'llm' && <LLMSettings />}
        {activeTab === 'app' && <AppSettings />}
        {activeTab === 'learned' && <LearnedSettings />}
        {activeTab === 'users' && isAdmin && (
          <UserSettings singleUser={Boolean(user?.single_user)} />
        )}
      </div>
    </div>
  )
}
