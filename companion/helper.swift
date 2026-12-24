import AppKit
import ApplicationServices
import Carbon.HIToolbox
import ScreenCaptureKit
import Vision

struct Stop: Error {
   let status: String
   let reason: String
}

func reply(_ value: [String: Any]) {
   let data = try! JSONSerialization.data(withJSONObject: value, options: [.sortedKeys])
   FileHandle.standardOutput.write(data + Data("\n".utf8))
}

func number(_ text: String) throws -> Double {
   guard let value = Double(text), value.isFinite else {
      throw Stop(status: "refused", reason: "A number was expected.")
   }

   return value
}

// Keys

let namedKeys: [String: Int] = [
   "return": kVK_Return, "enter": kVK_ANSI_KeypadEnter, "tab": kVK_Tab, "space": kVK_Space, "esc": kVK_Escape, "escape": kVK_Escape,
   "delete": kVK_Delete, "forwarddelete": kVK_ForwardDelete, "left": kVK_LeftArrow, "right": kVK_RightArrow, "up": kVK_UpArrow,
   "down": kVK_DownArrow, "home": kVK_Home, "end": kVK_End, "pageup": kVK_PageUp, "pagedown": kVK_PageDown,
   "f1": kVK_F1, "f2": kVK_F2, "f3": kVK_F3, "f4": kVK_F4, "f5": kVK_F5, "f6": kVK_F6,
   "f7": kVK_F7, "f8": kVK_F8, "f9": kVK_F9, "f10": kVK_F10, "f11": kVK_F11, "f12": kVK_F12,
]
let heldKeys: [String: CGEventFlags] = ["cmd": .maskCommand, "shift": .maskShift, "alt": .maskAlternate, "ctrl": .maskControl]

func character(for code: Int, layout: Data) -> String {
   var dead: UInt32 = 0
   var length = 0
   var letters = [UniChar](repeating: 0, count: 4)
   layout.withUnsafeBytes { bytes in
      let table = bytes.bindMemory(to: UCKeyboardLayout.self).baseAddress!
      let options = OptionBits(kUCKeyTranslateNoDeadKeysMask)
      UCKeyTranslate(table, UInt16(code), UInt16(kUCKeyActionDown), 0, UInt32(LMGetKbdType()), options, &dead, 4, &length, &letters)
   }

   return String(utf16CodeUnits: letters, count: length)
}

func keyLayout() throws -> Data {
   let source = TISCopyCurrentASCIICapableKeyboardLayoutInputSource().takeRetainedValue()
   guard let pointer = TISGetInputSourceProperty(source, kTISPropertyUnicodeKeyLayoutData) else {
      throw Stop(status: "unavailable", reason: "The keyboard layout could not be read.")
   }

   return Unmanaged<CFData>.fromOpaque(pointer).takeUnretainedValue() as Data
}

// The name keyCode reads back, or nil for a key that replay could not press.
func keyName(_ code: Int) -> String? {
   if let named = namedKeys.first(where: { $0.value == code && $0.key != "escape" }) {
      return named.key
   }

   guard let layout = try? keyLayout() else {
      return nil
   }

   let letter = character(for: code, layout: layout)
   let unusable = CharacterSet.controlCharacters.union(.whitespacesAndNewlines).union(CharacterSet(charactersIn: "+"))
   let isUsable = letter.count == 1 && letter.unicodeScalars.allSatisfy { !unusable.contains($0) }

   return isUsable ? letter : nil
}

func keyCode(_ name: String) throws -> CGKeyCode {
   if let code = namedKeys[name] {
      return CGKeyCode(code)
   }

   let layout = try keyLayout()
   guard name.count == 1, let code = (0..<128).first(where: { character(for: $0, layout: layout) == name }) else {
      throw Stop(status: "refused", reason: "There is no key called \(name).")
   }

   return CGKeyCode(code)
}

func controlPermission() -> String {
   let version = ProcessInfo.processInfo.operatingSystemVersion
   let isJoined = version.majorVersion == 27 && version.minorVersion < 3

   return isJoined ? "Device Control and Data Access" : "Accessibility"
}

func requireEvents() throws {
   guard CGPreflightPostEventAccess() else {
      throw Stop(status: "denied", reason: "macOS does not allow key presses and clicks from the app that runs Claude Code. Allow it under Privacy & Security, \(controlPermission()).")
   }

   guard !IsSecureEventInputEnabled() else {
      throw Stop(status: "off_limits", reason: "A password field has the keyboard. Nothing was sent.")
   }
}

func sendKeys(process: pid_t, keys: String) throws {
   try requireEvents()
   guard NSWorkspace.shared.frontmostApplication?.processIdentifier == process else {
      throw Stop(status: "not_in_front", reason: "Another app came to the front, so no keys were sent.")
   }

   let parts = keys.split(separator: "+", omittingEmptySubsequences: false).map(String.init)
   var flags: CGEventFlags = []
   for part in parts.dropLast() {
      guard let flag = heldKeys[part] else {
         throw Stop(status: "refused", reason: "\(part) cannot be held down. Use cmd, shift, alt or ctrl.")
      }

      flags.insert(flag)
   }

   let code = try keyCode(parts.last ?? "")
   for isDown in [true, false] {
      guard let event = CGEvent(keyboardEventSource: nil, virtualKey: code, keyDown: isDown) else {
         throw Stop(status: "failed", reason: "macOS did not make the key press.")
      }

      event.flags = flags
      event.postToPid(process)
   }

   reply(["status": "sent"])
}

func click(x: Double, y: Double) throws {
   try requireEvents()
   let home = CGEvent(source: nil)?.location
   let point = CGPoint(x: x, y: y)
   for kind in [CGEventType.mouseMoved, .leftMouseDown, .leftMouseUp] {
      let event = CGEvent(mouseEventSource: nil, mouseType: kind, mouseCursorPosition: point, mouseButton: .left)
      event?.setIntegerValueField(.mouseEventClickState, value: kind == .mouseMoved ? 0 : 1)
      event?.post(tap: .cghidEventTap)
      usleep(20_000)
   }

   if let home {
      CGEvent(mouseEventSource: nil, mouseType: .mouseMoved, mouseCursorPosition: home, mouseButton: .left)?.post(tap: .cghidEventTap)
   }

   reply(["status": "sent"])
}

// Pictures and words

let noPicture = Stop(status: "unavailable", reason: "macOS did not give a picture of that window.")

func picture(process: pid_t, frame: CGRect) async throws -> (CGImage, CGRect) {
   guard CGPreflightScreenCaptureAccess() else {
      throw Stop(status: "denied", reason: "macOS does not allow screen capture from the app that runs Claude Code. Allow it under Privacy & Security, Screen & System Audio Recording.")
   }

   // ScreenCaptureKit aborts in a plain command unless the window server connection is open.
   _ = CGMainDisplayID()

   let content: SCShareableContent
   do {
      content = try await SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: true)
   } catch {
      throw noPicture
   }

   let near = content.windows.first { window in
      let isOwner = window.owningApplication?.processID == process
      let distance = abs(window.frame.minX - frame.minX) + abs(window.frame.minY - frame.minY)
      let growth = abs(window.frame.width - frame.width) + abs(window.frame.height - frame.height)

      return isOwner && distance + growth < 8
   }
   guard let window = near else {
      throw Stop(status: "not_found", reason: "That window is not on the screen.")
   }

   let filter = SCContentFilter(desktopIndependentWindow: window)
   let settings = SCStreamConfiguration()
   settings.width = Int(window.frame.width * CGFloat(filter.pointPixelScale))
   settings.height = Int(window.frame.height * CGFloat(filter.pointPixelScale))
   settings.showsCursor = false

   do {
      return (try await SCScreenshotManager.captureImage(contentFilter: filter, configuration: settings), window.frame)
   } catch {
      throw noPicture
   }
}

func words(in image: CGImage, frame: CGRect, level: String) throws -> [[String: Any]] {
   let request = VNRecognizeTextRequest()
   request.recognitionLevel = level == "accurate" ? .accurate : .fast
   request.usesLanguageCorrection = false
   request.automaticallyDetectsLanguage = true
   try VNImageRequestHandler(cgImage: image).perform([request])

   return (request.results ?? []).compactMap { found in
      guard let best = found.topCandidates(1).first else {
         return nil
      }

      let box = found.boundingBox
      let x = frame.minX + (box.midX * frame.width)
      let y = frame.minY + ((1 - box.midY) * frame.height)

      return ["text": best.string, "x": x.rounded(), "y": y.rounded(), "sure": (Double(best.confidence) * 100).rounded() / 100]
   }
}

// macOS prepares the accurate model once for each new program, which can take a minute.
func prepare() throws {
   alarm(300)
   let space = CGColorSpaceCreateDeviceGray()
   guard let page = CGContext(data: nil, width: 400, height: 100, bitsPerComponent: 8, bytesPerRow: 0, space: space, bitmapInfo: 0) else {
      throw Stop(status: "failed", reason: "The sample picture could not be made.")
   }

   page.setFillColor(gray: 1, alpha: 1)
   page.fill(CGRect(x: 0, y: 0, width: 400, height: 100))
   page.setFillColor(gray: 0, alpha: 1)
   let sample = NSAttributedString(string: "Sample 123", attributes: [.font: NSFont.systemFont(ofSize: 40)])
   page.textPosition = CGPoint(x: 20, y: 30)
   CTLineDraw(CTLineCreateWithAttributedString(sample), page)
   let found = try words(in: page.makeImage()!, frame: .zero, level: "accurate")
   reply(["status": found.isEmpty ? "failed" : "ok"])
}

func save(_ image: CGImage, to path: String) throws {
   guard let data = NSBitmapImageRep(cgImage: image).representation(using: .png, properties: [:]) else {
      throw Stop(status: "failed", reason: "The picture could not be made.")
   }

   let file = open(path, O_CREAT | O_EXCL | O_WRONLY | O_NOFOLLOW, 0o600)
   guard file >= 0 else {
      throw Stop(status: "failed", reason: "The picture could not be saved. A file with that name may exist.")
   }

   try FileHandle(fileDescriptor: file, closeOnDealloc: true).write(contentsOf: data)
}

func loadImage(_ path: String) throws -> CGImage {
   guard let source = CGImageSourceCreateWithURL(URL(fileURLWithPath: path) as CFURL, nil), let image = CGImageSourceCreateImageAtIndex(source, 0, nil) else {
      throw Stop(status: "unavailable", reason: "That file is not a picture macOS can read.")
   }

   return image
}

// Watching a demonstration

protocol Control {
   func attribute(_ name: String) -> Any?
   func actions() -> [String]
   func isSame(as other: Control) -> Bool
}

struct Live: Control {
   let element: AXUIElement

   func wrapped(_ found: CFTypeRef) -> Any {
      if CFGetTypeID(found) == AXUIElementGetTypeID() {
         return Live(element: found as! AXUIElement)
      }

      if CFGetTypeID(found) == CFArrayGetTypeID() {
         return (found as! [CFTypeRef]).map(wrapped)
      }

      return found
   }

   func attribute(_ name: String) -> Any? {
      var found: CFTypeRef?
      guard AXUIElementCopyAttributeValue(element, name as CFString, &found) == .success, let value = found else {
         return nil
      }

      return wrapped(value)
   }

   func actions() -> [String] {
      var found: CFArray?
      guard AXUIElementCopyActionNames(element, &found) == .success else {
         return []
      }

      return found as? [String] ?? []
   }

   func isSame(as other: Control) -> Bool {
      guard let live = other as? Live else {
         return false
      }

      return CFEqual(element, live.element)
   }
}

// A control written down as JSON, for rehearsals.
final class Made: Control {
   let fields: [String: Any]
   let parent: Made?
   var children: [Made] = []

   init(_ fields: [String: Any], parent: Made?) {
      self.fields = fields
      self.parent = parent
      children = (fields["AXChildren"] as? [[String: Any]] ?? []).map { Made($0, parent: self) }
   }

   func attribute(_ name: String) -> Any? {
      switch name {
      case "AXParent":
         return parent
      case "AXChildren":
         return children
      case "AXTitleUIElement":
         return (fields[name] as? [String: Any]).map { Made($0, parent: nil) }
      default:
         return fields[name]
      }
   }

   func actions() -> [String] {
      fields["actions"] as? [String] ?? []
   }

   func isSame(as other: Control) -> Bool {
      (other as? Made) === self
   }
}

// Names follow core/screen.py, so that replay finds what was clicked. nil means see takes the name from
// what a field holds, and that is never read.

let textFieldRoles = ["textfield", "textarea", "searchfield", "combobox"]
let windowButtons = ["AXCloseButton": "close", "AXMinimizeButton": "minimize", "AXZoomButton": "zoom", "AXFullScreenButton": "zoom"]
let renamedSubroles = ["AXSwitch": "switch", "AXSearchField": "searchfield", "AXToggle": "checkbox"]
let pressActions = ["AXPress", "AXPick", "AXConfirm", "AXOpen"]
let secureField = "AXSecureTextField"

func text(_ control: Control, _ name: String) -> String {
   control.attribute(name) as? String ?? ""
}

func children(_ control: Control) -> [Control] {
   (control.attribute("AXChildren") as? [Any] ?? []).compactMap { $0 as? Control }
}

func shortRole(_ control: Control) -> String {
   if let renamed = renamedSubroles[text(control, "AXSubrole")] {
      return renamed
   }

   let role = text(control, "AXRole")
   let plain = (role.hasPrefix("AX") ? String(role.dropFirst(2)) : role).lowercased()

   return plain == "statictext" ? "text" : plain
}

func holdsText(_ field: Control) -> Bool {
   (field.attribute("AXNumberOfCharacters") as? Int) != 0
}

func fieldLabel(_ field: Control) -> String? {
   if let title = field.attribute("AXTitleUIElement") as? Control {
      let isFilledField = textFieldRoles.contains(shortRole(title)) && holdsText(title)
      if isFilledField {
         return nil
      }

      var words = text(title, "AXValue")
      if words.isEmpty {
         words = text(title, "AXTitle")
      }

      words = words.trimmingCharacters(in: .whitespacesAndNewlines)
      if !words.isEmpty {
         while words.hasSuffix(":") {
            words.removeLast()
         }

         return words
      }
   }

   return text(field, "AXPlaceholderValue")
}

func shownName(_ control: Control) -> String? {
   let role = shortRole(control)
   let subrole = text(control, "AXSubrole")
   let own = [text(control, "AXTitle"), text(control, "AXDescription")].first { !$0.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty }
   var label = own ?? windowButtons[subrole] ?? ""

   if label.isEmpty {
      let isField = textFieldRoles.contains(role) || subrole == secureField
      if role == "text" {
         label = text(control, "AXValue")
      } else if isField {
         guard let words = fieldLabel(control) else {
            return nil
         }

         label = words
      }
   }

   if !label.isEmpty {
      return label
   }

   let identifier = text(control, "AXIdentifier")
   let isMeant = !identifier.isEmpty && !identifier.hasPrefix("_NS")
   if isMeant {
      return "#" + identifier
   }

   return role == "row" ? rowName(control) : ""
}

// see gives a nameless row the first text inside it, in reading order.
func rowName(_ row: Control) -> String? {
   var waiting = Array(children(row).reversed())
   var looked = 0
   while let item = waiting.popLast(), looked < 400 {
      looked += 1
      let role = shortRole(item)
      if role == "row" {
         continue
      }

      if role == "text" || role == "textfield" {
         let isFilledField = role == "textfield" && text(item, "AXSubrole") != secureField && holdsText(item)
         guard !isFilledField, let name = shownName(item) else {
            return nil
         }

         var shown = ""
         if role == "text" {
            let value = item.attribute("AXValue")
            let amount = value as? NSNumber
            shown = value as? String ?? (amount?.doubleValue == 0 ? "" : amount?.stringValue ?? "")
         }

         let found = shown.isEmpty ? name : shown
         if !found.isEmpty {
            return found
         }
      }

      waiting += children(item).reversed()
   }

   return ""
}

let actingKeys = [kVK_Return, kVK_ANSI_KeypadEnter, kVK_Tab, kVK_Escape, kVK_LeftArrow, kVK_RightArrow, kVK_UpArrow, kVK_DownArrow]
let dragDistance = 5.0

final class Watcher {
   let process: pid_t
   let hit: (CGPoint) -> (Control, pid_t)?
   let focused: () -> Control?
   let isFront: () -> Bool
   let isSecret: () -> Bool
   var steps: [[String: Any]] = []
   var pressedAt = CGPoint.zero
   var isDragged = false
   var typedIn: Control?
   var tap: CFMachPort?

   init(process: pid_t, hit: @escaping (CGPoint) -> (Control, pid_t)?, focused: @escaping () -> Control?, isFront: @escaping () -> Bool, isSecret: @escaping () -> Bool) {
      self.process = process
      self.hit = hit
      self.focused = focused
      self.isFront = isFront
      self.isSecret = isSecret
   }

   func note(_ kind: String) {
      if steps.last?["kind"] as? String != kind {
         steps.append(["kind": kind])
      }
   }

   func chain(_ control: Control) -> [[String: String]] {
      var rows: [[String: String]] = []
      var current: Control? = control
      while let item = current, rows.count < 40 {
         let name = shownName(item)
         var row = ["role": text(item, "AXRole"), "subrole": text(item, "AXSubrole"), "name": name ?? ""]
         if name == nil {
            row["unread"] = "yes"
         }

         if row["role"] == "AXMenuItem" && !item.actions().contains(where: pressActions.contains) {
            row["dead"] = "yes"
         }

         rows.append(row)
         current = item.attribute("AXParent") as? Control
      }

      return rows
   }

   func seen(_ type: CGEventType, _ event: CGEvent) {
      switch type {
      case .leftMouseDown:
         clicked(event, kind: event.flags.contains(.maskControl) ? "right_click" : "click")
      case .rightMouseDown, .otherMouseDown:
         clicked(event, kind: "right_click")
      case .leftMouseDragged:
         dragged(to: event.location)
      case .keyDown:
         pressed(event)
      case .tapDisabledByTimeout, .tapDisabledByUserInput:
         note("missed")
         if let tap {
            CGEvent.tapEnable(tap: tap, enable: true)
         }
      default:
         break
      }
   }

   func clicked(_ event: CGEvent, kind: String) {
      pressedAt = event.location
      isDragged = false
      guard let (control, owner) = hit(event.location) else {
         note("unread")
         return
      }

      guard owner == process else {
         if steps.last?["process"] as? Int != Int(owner) {
            steps.append(["kind": "elsewhere", "process": Int(owner)])
         }

         return
      }

      var step: [String: Any] = ["kind": kind, "chain": chain(control)]
      if kind == "click" {
         step["clicks"] = Int(event.getIntegerValueField(.mouseEventClickState))
      }

      steps.append(step)
   }

   func dragged(to point: CGPoint) {
      let distance = hypot(point.x - pressedAt.x, point.y - pressedAt.y)
      let isNews = !isDragged && distance > dragDistance
      if isNews {
         isDragged = true
         steps.append(["kind": "drag"])
      }
   }

   // Typed letters are never kept. Only shortcuts and keys that act on their own are, and the fact that a field was typed into.
   func pressed(_ event: CGEvent) {
      guard isFront() else {
         return
      }

      let field = isSecret() ? nil : focused()
      let isPassword = isSecret() || field.map { text($0, "AXSubrole") == secureField } == true
      if isPassword {
         note("password")
         return
      }

      let flags = event.flags
      let code = Int(event.getIntegerValueField(.keyboardEventKeycode))
      let isShortcut = flags.contains(.maskCommand) || flags.contains(.maskControl)
      guard isShortcut || actingKeys.contains(code) else {
         noteTyping(field)
         return
      }

      guard let key = keyName(code) else {
         note("unnamed_key")
         return
      }

      let held: [(String, CGEventFlags)] = [("alt", .maskAlternate), ("cmd", .maskCommand), ("ctrl", .maskControl), ("shift", .maskShift)]
      let names = held.filter { flags.contains($0.1) }.map { $0.0 } + [key]
      steps.append(["kind": "keys", "keys": names.joined(separator: "+")])
   }

   func noteTyping(_ field: Control?) {
      guard let field else {
         note("unread")
         return
      }

      let isSame = steps.last?["kind"] as? String == "typing" && typedIn.map { field.isSame(as: $0) } == true
      if !isSame {
         typedIn = field
         steps.append(["kind": "typing", "chain": chain(field)])
      }
   }

   func run(seconds: Double) throws {
      let watched: [CGEventType] = [.leftMouseDown, .rightMouseDown, .otherMouseDown, .leftMouseDragged, .keyDown]
      let mask = watched.reduce(CGEventMask(0)) { $0 | CGEventMask(1 << $1.rawValue) }
      let callback: CGEventTapCallBack = { _, type, event, context in
         Unmanaged<Watcher>.fromOpaque(context!).takeUnretainedValue().seen(type, event)

         return Unmanaged.passUnretained(event)
      }
      let context = Unmanaged.passUnretained(self).toOpaque()
      guard let made = CGEvent.tapCreate(tap: .cgSessionEventTap, place: .headInsertEventTap, options: .listenOnly, eventsOfInterest: mask, callback: callback, userInfo: context) else {
         throw Stop(status: "denied", reason: "macOS does not allow watching clicks from the app that runs Claude Code. Allow it under Privacy & Security, \(controlPermission()).")
      }

      tap = made
      CFRunLoopAddSource(CFRunLoopGetMain(), CFMachPortCreateRunLoopSource(nil, made, 0), .commonModes)
      reply(["status": "watching"])
      let end = Date(timeIntervalSinceNow: seconds)
      while Date() < end {
         CFRunLoopRunInMode(.defaultMode, end.timeIntervalSinceNow, false)
      }

      reply(["status": "ok", "steps": steps])
   }
}

func liveWatcher(process: pid_t) -> Watcher {
   let everything = AXUIElementCreateSystemWide()

   return Watcher(
      process: process,
      hit: { point in
         var found: AXUIElement?
         guard AXUIElementCopyElementAtPosition(everything, Float(point.x), Float(point.y), &found) == .success, let element = found else {
            return nil
         }

         var owner: pid_t = 0
         AXUIElementGetPid(element, &owner)

         return (Live(element: element), owner)
      },
      focused: { Live(element: AXUIElementCreateApplication(process)).attribute("AXFocusedUIElement") as? Control },
      isFront: { NSWorkspace.shared.frontmostApplication?.processIdentifier == process },
      isSecret: { IsSecureEventInputEnabled() }
   )
}

// Runs made-up events over a made-up window, so watching can be checked without touching the screen. Nothing is posted.
func rehearse(_ script: String) throws {
   guard let given = try? JSONSerialization.jsonObject(with: Data(script.utf8)) as? [String: Any] else {
      throw Stop(status: "refused", reason: "A rehearsal is written as JSON.")
   }

   let root = Made(given["tree"] as? [String: Any] ?? [:], parent: nil)
   var current: [String: Any] = [:]

   func control(_ path: Any?) -> Made? {
      guard let indexes = path as? [Int] else {
         return nil
      }

      return indexes.reduce(Optional(root)) { found, index in found.flatMap { $0.children.indices.contains(index) ? $0.children[index] : nil } }
   }

   let watcher = Watcher(
      process: 1,
      hit: { _ in control(current["at"]).map { ($0, pid_t(current["owner"] as? Int ?? 1)) } },
      focused: { control(current["focus"]) },
      isFront: { true },
      isSecret: { current["secret"] as? Bool ?? false }
   )
   let mice: [String: CGEventType] = ["down": .leftMouseDown, "right": .rightMouseDown, "drag": .leftMouseDragged]

   for item in given["events"] as? [[String: Any]] ?? [] {
      current = item
      let kind = item["type"] as? String ?? ""
      let point = CGPoint(x: item["x"] as? Double ?? 0, y: item["y"] as? Double ?? 0)
      let type = mice[kind] ?? .keyDown
      let made = kind == "key"
         ? CGEvent(keyboardEventSource: nil, virtualKey: CGKeyCode(item["code"] as? Int ?? 0), keyDown: true)
         : CGEvent(mouseEventSource: nil, mouseType: type, mouseCursorPosition: point, mouseButton: kind == "right" ? .right : .left)
      guard let event = made else {
         throw Stop(status: "failed", reason: "macOS did not make the event.")
      }

      event.flags = (item["flags"] as? [String] ?? []).reduce(into: CGEventFlags()) { flags, name in flags.formUnion(heldKeys[name] ?? []) }
      if kind != "key" {
         event.setIntegerValueField(.mouseEventClickState, value: Int64(item["clicks"] as? Int ?? 1))
      }

      watcher.seen(type, event)
   }

   reply(["status": "ok", "steps": watcher.steps])
}

func answer(_ arguments: [String]) async throws {
   let command = arguments.first ?? ""
   let rest = Array(arguments.dropFirst())

   func window() async throws -> (CGImage, CGRect) {
      let sides = try rest[1...4].map(number)
      return try await picture(process: pid_t(number(rest[0])), frame: CGRect(x: sides[0], y: sides[1], width: sides[2], height: sides[3]))
   }

   switch (command, rest.count) {
   case ("check", 0):
      reply([
         "status": "ok", "accessibility": AXIsProcessTrusted(), "screen_capture": CGPreflightScreenCaptureAccess(),
         "send_events": CGPreflightPostEventAccess(), "watch_events": CGPreflightListenEventAccess(),
      ])
   case ("keys", 2):
      try sendKeys(process: pid_t(number(rest[0])), keys: rest[1])
   case ("click", 2):
      try click(x: number(rest[0]), y: number(rest[1]))
   case ("words", 6):
      let (image, frame) = try await window()
      reply(["status": "ok", "words": try words(in: image, frame: frame, level: rest[5])])
   case ("rehearse", 1):
      try rehearse(rest[0])
   case ("prepare", 0):
      try prepare()
   case ("capture", 6):
      let (image, _) = try await window()
      try save(image, to: rest[5])
      reply(["status": "ok", "width": image.width, "height": image.height])
   case ("image-words", 2):
      let image = try loadImage(rest[0])
      reply(["status": "ok", "words": try words(in: image, frame: CGRect(x: 0, y: 0, width: image.width, height: image.height), level: rest[1])])
   default:
      throw Stop(status: "refused", reason: "Unknown helper command.")
   }
}

let arguments = Array(CommandLine.arguments.dropFirst())
do {
   if arguments.count == 3 && arguments[0] == "watch" {
      try liveWatcher(process: pid_t(number(arguments[1]))).run(seconds: min(number(arguments[2]), 300))
   } else {
      try await answer(arguments)
   }
} catch let stop as Stop {
   reply(["status": stop.status, "reason": stop.reason])
   exit(2)
} catch {
   reply(["status": "failed", "reason": "The helper stopped on a macOS error."])
   exit(2)
}
