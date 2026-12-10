import { Editor } from './components/Editor'

// The passcode screen is turned off for now. The backend still checks a passcode on
// every call, so the site sends the default one ("0000", see convex/passcode.ts).
// To bring the screen back, restore the previous version of this file from git.
const PASSCODE = '0000'

// /?setup opens Frames > Add frame (handy to bookmark or share).
function readSetupLink(): boolean {
  const params = new URLSearchParams(location.search)
  if (!params.has('setup')) return false
  params.delete('setup')
  const rest = params.toString()
  history.replaceState(null, '', location.pathname + (rest ? `?${rest}` : ''))
  return true
}
const setupLink = readSetupLink()

export default function App() {
  return <Editor passcode={PASSCODE} openSetup={setupLink} />
}
