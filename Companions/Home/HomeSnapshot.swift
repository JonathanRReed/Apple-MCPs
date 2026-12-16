import HomeKit
import SwiftUI

@MainActor
final class HomeReader: NSObject, ObservableObject, HMHomeManagerDelegate {
    private var manager: HMHomeManager?
    @Published var homes: [HMHome] = []
    @Published var status = "Choose a home to save a local snapshot."
    @Published private(set) var refreshTask: Task<Void, Never>?
    let file = URL.applicationSupportDirectory.appending(path: "AppleMCPs/HomeSnapshot/home.json")

    func connect() {
        status = "Loading homes…"
        let manager = HMHomeManager()
        self.manager = manager
        manager.delegate = self
    }

    nonisolated func homeManagerDidUpdateHomes(_ manager: HMHomeManager) {
        Task { @MainActor [weak self] in self?.updateHomes() }
    }

    nonisolated func homeManager(_ manager: HMHomeManager, didUpdate status: HMHomeManagerAuthorizationStatus) {
        Task { @MainActor [weak self] in self?.updateHomes() }
    }

    private func updateHomes() {
        guard let manager else { return }
        homes = manager.authorizationStatus.contains(.authorized) ? manager.homes : []
        status = homes.isEmpty ? "No homes available. Check Home access in Settings." : "Choose a home to refresh."
    }

    private static func read(_ item: HMAccessory) async -> Accessory {
        let fields = [HMCharacteristicTypePowerState: "power", HMCharacteristicTypeBrightness: "brightness_percent",
                      HMCharacteristicTypeCurrentTemperature: "temperature_c",
                      HMCharacteristicTypeCurrentRelativeHumidity: "humidity_percent",
                      HMCharacteristicTypeCurrentLightLevel: "illuminance_lux"]
        var readings: [String: Double] = [:]
        if item.isReachable {
            for service in item.services {
                for value in service.characteristics {
                    if Task.isCancelled { break }
                    guard let key = fields[value.characteristicType],
                          value.properties.contains(HMCharacteristicPropertyReadable) else { continue }
                    do {
                        try await value.readValue()
                        if let number = value.value as? NSNumber, number.doubleValue.isFinite {
                            var label = "\(service.name).\(key)"
                            var index = 1
                            while readings[label] != nil {
                                index += 1
                                label = "\(service.name) \(index).\(key)"
                            }
                            readings[label] = number.doubleValue
                        }
                    } catch { continue }
                }
            }
        }
        return Accessory(room: item.room?.name, name: item.name, reachable: item.isReachable, readings: readings)
    }

    func refresh(_ home: HMHome) {
        guard refreshTask == nil else { return }
        refreshTask = Task { await capture(home) }
    }

    func cancel() {
        refreshTask?.cancel()
        status = "Cancelling refresh…"
    }

    private func capture(_ home: HMHome) async {
        defer { refreshTask = nil }
        let started = Date()
        let items = home.accessories
        var ordered = [Accessory?](repeating: nil, count: items.count)
        status = "Reading \(items.count) accessories…"
        await withTaskGroup(of: (Int, Accessory).self) { group in
            var next = 0
            for index in items.indices.prefix(4) {
                group.addTask { @MainActor in (index, await Self.read(items[index])) }
                next += 1
            }
            for await (index, result) in group {
                ordered[index] = result
                if !Task.isCancelled && next < items.count {
                    let pending = next
                    group.addTask { @MainActor in (pending, await Self.read(items[pending])) }
                    next += 1
                }
            }
        }
        guard !Task.isCancelled else {
            status = "Refresh cancelled. The previous snapshot is unchanged."
            return
        }
        let devices = ordered.compactMap { $0 }
        guard manager?.authorizationStatus.contains(.authorized) == true,
              homes.contains(where: { $0.uniqueIdentifier == home.uniqueIdentifier }) else {
            status = "Home access changed. Refresh again."
            return
        }
        let snapshot = Snapshot(captured_at: started, home: home.name, rooms: home.rooms.map(\.name),
                                scenes: home.actionSets.map(\.name), accessories: devices)
        do {
            try snapshot.save(to: file)
            status = "Saved \(devices.count) accessories at \(started.formatted())."
        } catch {
            status = "Could not save the snapshot."
        }
    }
}

@main
struct HomeSnapshot: App {
    @StateObject private var reader = HomeReader()
    var body: some Scene {
        WindowGroup {
            Form {
                Section("Home access") {
                    Button("Load homes") { reader.connect() }
                    ForEach(reader.homes, id: \.uniqueIdentifier) { home in
                        Button("Refresh \(home.name)") { reader.refresh(home) }
                    }
                }.disabled(reader.refreshTask != nil)
                if reader.refreshTask != nil {
                    Button("Cancel refresh", role: .cancel) { reader.cancel() }
                }
                Section("Snapshot") {
                    Text(reader.status)
                    Text(reader.file.path).textSelection(.enabled)
                }
            }.formStyle(.grouped)
        }
    }
}
