import { useState } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import {
  getSetting,
  createOrUpdateSetting,
  regenerateTodayNewspaper,
} from "../../services/api";
import { Save, Newspaper, Languages, Compass } from "lucide-react";

/** Languages a reader can choose to lead a story that has several versions */
export const STORY_LANGUAGES: { code: string; name: string }[] = [
  { code: "en", name: "English" },
  { code: "de", name: "German" },
  { code: "fr", name: "French" },
  { code: "lb", name: "Luxembourgish" },
  { code: "nl", name: "Dutch" },
  { code: "es", name: "Spanish" },
  { code: "it", name: "Italian" },
  { code: "pt", name: "Portuguese" },
  { code: "pl", name: "Polish" },
  { code: "sv", name: "Swedish" },
  { code: "da", name: "Danish" },
  { code: "no", name: "Norwegian" },
];

/** How many loosely related stories Today carries (``widen_view``) */
export const WIDEN_VIEW_CHOICES: { value: string; label: string }[] = [
  { value: "off", label: "Off" },
  { value: "few", label: "Few (about 1 in 10 stories, at most 3)" },
  { value: "more", label: "More (about 2 in 10 stories, at most 5)" },
];
const DEFAULT_WIDEN_VIEW = "few";

export default function AppSettings() {
  const queryClient = useQueryClient();
  const [draft, setDraft] = useState<string | null>(null); // null = not edited
  const [languageDraft, setLanguageDraft] = useState<string | null>(null);

  // No setting yet means no preference
  const { data: languageSetting } = useQuery({
    queryKey: ["settings", "story_language"],
    queryFn: () => getSetting("story_language"),
    retry: false,
  });
  const storyLanguage = languageDraft ?? languageSetting?.value ?? "";

  // No setting yet means the default
  const [widenDraft, setWidenDraft] = useState<string | null>(null);
  const { data: widenSetting } = useQuery({
    queryKey: ["settings", "widen_view"],
    queryFn: () => getSetting("widen_view"),
    retry: false,
  });
  const savedWiden = WIDEN_VIEW_CHOICES.some((c) => c.value === widenSetting?.value)
    ? widenSetting!.value
    : DEFAULT_WIDEN_VIEW;
  const widenView = widenDraft ?? savedWiden;

  const { data: titleSetting } = useQuery({
    queryKey: ["settings", "newspaper_title"],
    queryFn: () => getSetting("newspaper_title"),
    retry: false,
  });

  const newspaperTitle = draft ?? titleSetting?.value ?? "";

  const saveMutation = useMutation({
    mutationFn: async ({
      title,
      language,
      widen,
    }: {
      title: string;
      language: string;
      widen: string;
    }) => {
      await createOrUpdateSetting({ key: "newspaper_title", value: title });
      await createOrUpdateSetting({ key: "story_language", value: language });
      await createOrUpdateSetting({ key: "widen_view", value: widen });
      // A changed share puts today's front page together again, so that
      // switched-off stories are gone when the reader goes back to it
      if (widen !== savedWiden) await regenerateTodayNewspaper();
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["settings"] });
      alert("Settings saved successfully!");
    },
    onError: (error) => {
      alert(`Failed to save settings: ${error.message}`);
    },
  });

  const handleSave = (e: React.FormEvent) => {
    e.preventDefault();
    saveMutation.mutate({
      title: newspaperTitle,
      language: storyLanguage,
      widen: widenView,
    });
  };

  return (
    <div className="space-y-6">
      <div>
        <h2 className="newspaper-heading text-2xl mb-2">Appearance Settings</h2>
        <p className="text-sm text-newspaper-600">
          Customize how your newspaper looks and feels
        </p>
      </div>

      <form onSubmit={handleSave} className="space-y-6">
        {/* Newspaper Title */}
        <div className="border border-newspaper-300 p-6 bg-white">
          <div className="flex items-center gap-2 mb-4">
            <Newspaper className="w-5 h-5" />
            <h3 className="font-semibold text-lg">Newspaper Title</h3>
          </div>

          <div className="space-y-4">
            <div>
              <label className="block text-sm font-medium mb-2">
                Custom Title
              </label>
              <input
                type="text"
                value={newspaperTitle}
                onChange={(e) => setDraft(e.target.value)}
                className="w-full px-3 py-2 border border-newspaper-300 focus:outline-hidden focus:border-newspaper-900 font-serif text-lg"
                placeholder="CURIO"
              />
              <p className="text-xs text-newspaper-600 mt-2">
                Leave empty to use default "CURIO". Your custom title will
                appear in the header.
              </p>
            </div>

            {/* Preview */}
            <div className="border-t border-newspaper-300 pt-4">
              <p className="text-xs font-semibold text-newspaper-600 mb-2">
                Preview:
              </p>
              <div className="border border-newspaper-300 p-4 bg-newspaper-50">
                <div className="flex flex-col items-center">
                  {/* Top line */}
                  <div className="w-full border-t border-newspaper-900 mb-2"></div>

                  {/* Logo and title row */}
                  <div className="relative w-full mb-2">
                    {/* Left side: Logo and ornament */}
                    <div className="absolute left-0 top-0 flex items-center gap-2">
                      <img
                        src="/logo.png"
                        alt="Curio Logo"
                        className="w-12 h-12 object-contain"
                      />
                      {/* Ornament */}
                      <div className="flex flex-col items-center shrink-0">
                        <div className="w-8 h-px bg-newspaper-900 mb-0.5"></div>
                        <div className="w-6 h-px bg-newspaper-900 mb-0.5"></div>
                        <div className="w-4 h-px bg-newspaper-900"></div>
                      </div>
                    </div>

                    {/* Main title - centered */}
                    <div className="text-center px-20">
                      <h1 className="newspaper-heading text-3xl tracking-tighter leading-none">
                        {newspaperTitle || "Curio Times"}
                      </h1>
                      <p className="text-xs mt-0.5 text-newspaper-600 font-serif italic">
                        Your Personalized News Digest
                      </p>
                    </div>

                    {/* Right side: Ornament and spacer */}
                    <div className="absolute right-0 top-0 flex items-center gap-2">
                      {/* Ornament */}
                      <div className="flex flex-col items-center shrink-0">
                        <div className="w-8 h-px bg-newspaper-900 mb-0.5"></div>
                        <div className="w-6 h-px bg-newspaper-900 mb-0.5"></div>
                        <div className="w-4 h-px bg-newspaper-900"></div>
                      </div>
                      {/* Invisible spacer */}
                      <div className="w-12 h-12"></div>
                    </div>
                  </div>

                  {/* Bottom line */}
                  <div className="w-full border-b border-newspaper-900"></div>
                </div>
              </div>
            </div>
          </div>
        </div>

        {/* Story language */}
        <div className="border border-newspaper-300 p-6 bg-white">
          <div className="flex items-center gap-2 mb-4">
            <Languages className="w-5 h-5" />
            <h3 className="font-semibold text-lg">Story Language</h3>
          </div>
          <label htmlFor="story-language" className="block text-sm font-medium mb-2">
            Language that leads a story
          </label>
          <select
            id="story-language"
            value={storyLanguage}
            onChange={(e) => setLanguageDraft(e.target.value)}
            className="w-full px-3 py-2 border border-newspaper-300 bg-white focus:outline-hidden focus:border-newspaper-900"
          >
            <option value="">No preference (most relevant article leads)</option>
            {STORY_LANGUAGES.map((language) => (
              <option key={language.code} value={language.code}>
                {language.name}
              </option>
            ))}
          </select>
          <p className="text-xs text-newspaper-600 mt-2">
            When several sources in different languages cover the same story,
            the version in this language is shown first and the others are
            listed under it. Takes effect the next time the newspaper is put
            together.
          </p>
        </div>

        {/* Loosely related stories */}
        <div className="border border-newspaper-300 p-6 bg-white">
          <div className="flex items-center gap-2 mb-4">
            <Compass className="w-5 h-5" />
            <h3 className="font-semibold text-lg">Beside Your Interests</h3>
          </div>
          <label htmlFor="widen-view" className="block text-sm font-medium mb-2">
            Loosely related stories on the front page
          </label>
          <select
            id="widen-view"
            value={widenView}
            onChange={(e) => setWidenDraft(e.target.value)}
            className="w-full px-3 py-2 border border-newspaper-300 bg-white focus:outline-hidden focus:border-newspaper-900"
          >
            {WIDEN_VIEW_CHOICES.map((choice) => (
              <option key={choice.value} value={choice.value}>
                {choice.label}
              </option>
            ))}
          </select>
          <p className="text-xs text-newspaper-600 mt-2">
            Adds stories that are loosely related to your interests to the
            front page, each marked "Beside your interests". Stories like
            the ones you downvoted are left out.
          </p>
        </div>

        <div className="flex gap-2">
          <button
            type="submit"
            disabled={saveMutation.isPending}
            className="flex items-center gap-2 px-4 py-2 bg-newspaper-900 text-white hover:bg-newspaper-700 transition-colors disabled:opacity-50"
          >
            <Save className="w-4 h-4" />
            {saveMutation.isPending ? "Saving..." : "Save Settings"}
          </button>

          {newspaperTitle && (
            <button
              type="button"
              onClick={() => setDraft("")}
              className="px-4 py-2 border border-newspaper-300 hover:bg-newspaper-100 transition-colors"
            >
              Reset to Default
            </button>
          )}
        </div>
      </form>
    </div>
  );
}
