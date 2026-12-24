<template>
  <div ref="wrapper" class="game-stream-wrapper" :class="{ handheld: touchDevice }">
    <!-- Loading / Launching -->
    <div
      v-if="(!streaming || waitingForSurface) && !interrupted && status !== 'error'"
      class="flex flex-center loading-container"
    >
      <div class="text-center">
        <q-spinner-dots size="56px" color="primary" class="q-mb-md" />
        <div class="text-body1 text-grey-3">
          {{ statusText || $t('playPage.launchingGame') }}
        </div>
        <q-btn flat color="grey-6" :label="$t('playPage.cancel')" @click="onBack" class="q-mt-xl" />
      </div>
    </div>

    <!-- Stream View -->
    <div
      v-show="((streaming && !waitingForSurface) || interrupted) && status !== 'error'"
      :inert="!!gameDialog"
      ref="streamContainerRef"
      class="stream-container"
      :class="{ 'side-by-side': splitVideo, editing: editing && !preview && !editorAction, 'layout-grid': editing && grid && !preview }"
      @pointerdown.capture="handleSurface"
      @pointermove.capture="handleSurface"
      @pointerup.capture="handleSurface"
      @pointercancel.capture="handleSurface"
      @lostpointercapture.capture="handleSurface"
      @click.capture="intercept"
    >
      <div v-if="editing && guide" class="layout-guides" :style="{ '--guide-x':guide.x+'px','--guide-y':guide.y+'px' }" />
      <TouchActionEditor v-if="editing && editorAction" :item="positions[editorAction.id]" :radial="editorAction.radial"
        @close="editorAction=null" @remove="changeAction(null)" @save="changeAction"/>
      <div v-if="editing" class="layout-tools">
        <q-btn flat dense :icon="preview?'mdi-pencil':'mdi-eye-outline'" :aria-pressed="preview" :aria-label="$t('playPage.layoutPreview')" @click="togglePreview" />
        <span v-if="preview" class="layout-hint">{{ $t('playPage.previewHint') }}</span>
        <template v-else>
        <template v-if="touchMode==='pad' && !keyboard">
          <q-btn flat dense icon="mdi-plus-circle-outline" :aria-label="$t('playPage.addAction')" @click="openAction(false)" />
          <q-btn flat dense icon="mdi-chart-donut" :aria-label="$t('playPage.addWheel')" @click="openAction(true)" />
          <q-btn v-if="positions[selected]?.items" flat dense icon="mdi-pencil" :aria-label="$t('playPage.editAction')" @click="openAction(isWheel(positions[selected]),selected)" />
        </template>
        <q-btn flat dense icon="mdi-grid" :aria-label="$t('playPage.layoutGrid')" :color="grid?'primary':undefined" :aria-pressed="grid" @click="grid=!grid" />
        <q-btn flat dense icon="mdi-undo" :aria-label="$t('playPage.layoutUndo')" :disable="!canUndo" @click="undo" />
        <q-btn
          flat
          dense
          icon="mdi-restore"
          :aria-label="$t('playPage.layoutReset')"
          @click="resetLayout"
        />
        <q-btn
          flat
          dense
          icon="mdi-close"
          :aria-label="$t('playPage.cancel')"
          @click="finishLayout(false)"
        />
        <q-btn
          flat
          dense
          color="positive"
          icon="mdi-check"
          :aria-label="$t('playPage.layoutSave')"
          @click="finishLayout(true)"
        />
        <label v-if="selected" class="layout-size">
          <q-icon name="mdi-resize" size="18px" />
          <input
            v-model.number="size"
            @change="endResize"
            type="range"
            min="50"
            max="200"
            step="5"
            :aria-label="$t('playPage.touchScale')"
          />
          <output>{{ size }}%</output>
        </label>
        <span v-else class="layout-hint">{{ $t('playPage.layoutHint') }}</span>
        </template>
      </div>
      <!-- The transparent Android video still participates in hit testing. Paint controls last. -->
      <div
        v-if="embedded"
        ref="videoRef"
        class="stream-video desktop-input"
        :class="{ 'relative-capture': relativeCaptured }"
        :style="{ cursor: captureMouse ? 'none' : 'default' }"
        tabindex="-1"
        @pointerdown="focusGame"
      />
      <video v-else-if="!desktop" ref="videoRef" autoplay playsinline muted class="stream-video" />
      <TouchGamepad
        ref="touchPad"
        v-if="
          streaming &&
          status !== 'error' &&
          touchDevice &&
          (editing
            ? !keyboard && touchMode !== 'mouse'
            : (!embedded || desktopTouch) &&
              touchMode === 'pad' &&
              !keyboard &&
              !controllerConnected)
        "
        :key="String(editing) + personal + layouts.game.value.index + preview"
        :class="{ 'edge-controls': android }"
        :preview="preview"
        :gcd-seconds="controls.gcdSeconds"
        :actions-blocked="interrupted || !!gameDialog || settingsOpen || !!editorAction"
        @key="stream.key"
        :fade="controls.touchFade && !editing"
        :left-control="controls.leftControl"
        :movement-speed="controls.movementSpeed"
        :right-control="controls.rightControl"
        :speed="controls.cameraSpeed"
        @toggle-toolbar="!editing && toggleByTap()"
        :lock-left="controls.lockLeft"
        :lock-right="controls.lockRight"
        :lock-radius="controls.lockRadius"
        :positions="positions"
        :style="{
          opacity: editing && !preview ? 1 : controls.touchOpacity / 100,
          '--pad-scale': controls.touchScale / 100,
          '--pad-inset': controls.touchInset + 'px',
        }"
        @input="stream.touchGamepad"
      />
      <TouchTrackpad
        v-if="
          touchDevice &&
          (!embedded || desktopTouch) &&
          streaming &&
          touchMode === 'mouse' &&
          !keyboard
        "
        :key="'mouse' + editing + personal + layouts.game.value.index"
        :positions="positions"
        :speed="controls.mouseSpeed"
        @move="stream.moveMouse"
        @button="stream.mouseButton"
      />
      <TouchKeyboard
        v-if="streaming && keyboard && !settingsOpen"
        data-move="keyboard"
        :style="gamePosition(positions.keyboard)"
        @key="stream.key"
        @close="keyboard = false"
      />
      <div v-if="settingsOpen && (toolbarVisible || interrupted)" class="pad-options">
        <div class="quick-quality">
          <strong>{{ $t('playPage.gameResolution') }} · {{ stats?.resolution }}</strong>
          <div class="row">
            <q-btn
              v-for="size in resolutions"
              :key="size"
              dense
              flat
              no-caps
              :label="size"
              @click="resizeTo(size)"
            />
          </div>
          <strong v-if="android || (desktop && network)"
            ><q-icon
              :name="
                network === 'ethernet'
                  ? 'mdi-ethernet'
                  : network === 'wifi'
                    ? 'mdi-wifi'
                    : 'mdi-signal-cellular-3'
              "
            />
            {{ $t('playPage.networkProfile') }} ·
            {{
              network === 'cellular'
                ? $t('playPage.cellular')
                : network === 'ethernet' || linkInfo.ethernet
                  ? 'Ethernet'
                  : 'Wi-Fi'
            }}
            <template v-if="network === 'wifi' && linkInfo.frequency">
              ·
              {{ linkInfo.frequency >= 5925 ? 6 : linkInfo.frequency >= 4900 ? 5 : 2.4 }}
              GHz</template
            ></strong
          >
          <label
            >{{ $t('playPage.fpsCap') }} · {{ stats?.targetFps || effective.fps }} /
            {{ quality.fps }}
            <input
              type="range"
              min="15"
              :max="android || desktop ? 120 : Math.max(60, saved.fps)"
              step="5"
              v-model.number="quality.fps"
              @input="queueQuality"
            />
            <small v-if="android && quality.fps > sourceFps">{{
              $t('playPage.nextFps', { fps: sourceFps })
            }}</small>
          </label>
          <label
            >{{ stats?.target || quality.bitrate }} / {{ quality.bitrate }} Mbit/s
            <input
              type="range"
              min="1"
              max="150"
              v-model.number="quality.bitrate"
              @input="setManualRate"
            />
          </label>
          <div v-if="android || desktop">
            <strong>{{ $t('playPage.framePacing') }}</strong>
            <div class="row">
              <q-btn
                v-for="mode in pacingModes"
                :key="mode"
                dense
                flat
                no-caps
                :aria-pressed="quality.framePacing === mode"
                :color="quality.framePacing === mode ? 'light-blue-3' : 'white'"
                :label="$t('playPage.pacingModes.' + mode)"
                @click="changePacing(mode)"
              />
            </div>
            <div v-if="android" class="text-caption">{{ $t('playPage.pacingHint') }}</div>
          </div>
          <q-toggle
            v-model="warningsEnabled"
            dense
            :label="$t('playPage.streamWarnings')"
            @update:model-value="saveWarnings"
          />
          <q-toggle
            v-if="qualityScope"
            :model-value="individualQuality"
            dense
            :label="$t('playPage.gameQualityOverride')"
            @update:model-value="changeQualityScope"
          />
          <q-toggle
            v-model="quality.adaptive"
            dense
            :label="$t(android ? 'playPage.adaptiveAndroid' : 'playPage.adaptive')"
            @update:model-value="changeAdaptation"
          />
          <q-toggle
            v-if="desktop || controllerConnected || phoneRumble"
            v-model="quality.rumble"
            dense
            :label="
              $t(desktop || controllerConnected ? 'settings.padRumble' : 'playPage.phoneRumble')
            "
            @update:model-value="tuneQuality"
          />
          <label v-if="(desktop || controllerConnected || phoneRumble) && quality.rumble">
            {{ $t('playPage.rumbleStrength') }} · {{ quality.rumbleStrength }}%
            <input
              type="range"
              min="0"
              max="100"
              step="5"
              v-model.number="quality.rumbleStrength"
              @change="tuneQuality"
            />
          </label>
          <details v-if="android || desktop">
            <summary>{{ $t('playPage.energySaver') }}</summary>
            <q-toggle
              dense
              v-model="quality.energySaver"
              :label="$t('playPage.energySaver')"
              @update:model-value="tuneQuality"
            />
            <p class="text-caption">
              {{ $t(desktop ? 'playPage.desktopEnergyHint' : 'playPage.energyHint') }}
            </p>
            <label v-if="quality.energySaver">
              {{ $t('playPage.playTarget') }} ·
              {{ quality.playMinutes ? quality.playMinutes + ' min' : $t('playPage.automatic') }}
              <input
                type="range"
                min="0"
                max="240"
                step="15"
                v-model.number="quality.playMinutes"
                @change="tuneQuality"
              />
            </label>
            <p class="text-caption">
              {{
                device.charging
                  ? $t(desktop ? 'playPage.laptopPower' : 'playPage.phoneCharging')
                  : device.minutes == null
                    ? $t('playPage.batteryLearning')
                    : $t('playPage.batteryTime', { minutes: device.minutes })
              }}
              <span v-if="quality.energySaver && quality.playMinutes && device.remaining != null">
                · {{ $t('playPage.targetLeft', { minutes: device.remaining }) }}
              </span>
            </p>
          </details>
          <details v-if="touchDevice">
            <summary>{{ $t('playPage.gameToolbar') }}</summary>
            <div class="bar-options">
              <q-toggle
                v-for="key in gameToolbarKeys(android)"
                :key="key"
                dense
                :model-value="shown(key)"
                :label="$t('playPage.' + key)"
                @update:model-value="toggleTool(key)"
              />
            </div>
          </details>
          <div class="text-caption">
            {{ $t('playPage.' + health) }} · {{ $t('playPage.packetLoss') }} ·
            {{ (stats?.loss || 0).toFixed(1) }}%
          </div>
        </div>
        <div v-if="gameId" class="profile-picker">
          <div class="row no-wrap items-center q-mb-xs">
            <strong>{{ $t('playPage.layoutProfile') }}</strong>
            <span class="ellipsis q-ml-sm">{{ gameTitle }}</span>
          </div>
          <div class="profile-switch" role="group" :aria-label="$t('playPage.layoutProfile')">
            <q-btn
              v-for="own in [false, true]"
              :key="String(own)"
              flat
              no-caps
              :aria-pressed="personal === own"
              :icon="own ? 'mdi-gamepad-variant' : 'mdi-earth'"
              :label="$t(own ? 'playPage.layoutGame' : 'playPage.layoutDefault')"
              @click="selectProfile(own)"
            />
          </div>
          <GameProfilePicker v-if="personal" :layouts="layouts" />
          <label class="row items-center justify-between q-mt-sm">
            {{ $t('playPage.sharedGcd') }}
            <select class="gcd-select" v-model="controls.gcdSeconds">
              <option :value="0">{{ $t('playPage.gcdOff') }}</option>
              <option v-for="n in 40" :key="n" :value="n/10">{{ (n/10).toLocaleString() }} s</option>
            </select>
          </label>
        </div>
        <details v-if="desktop && embedded">
          <summary>{{ $t('playPage.gameInputProfile') }}</summary>
          <div class="column">
            <q-toggle
              v-for="name in ['relative', 'swapMouse', 'reverseScroll', 'swapFace']"
              :key="name"
              v-model="controls[name]"
              dense
              :label="$t('playPage.input' + name)"
            />
            <label
              >{{ $t('settings.mouseSpeed') }} · {{ controls.mouseSpeed }}×
              <input
                type="range"
                min="0.1"
                max="3"
                step="0.1"
                v-model.number="controls.mouseSpeed"
              />
            </label>
            <label
              >{{ $t('playPage.inputDeadzone') }} · {{ Math.round(controls.deadzone * 100) }}%
              <input
                type="range"
                min="0"
                max="0.45"
                step="0.01"
                v-model.number="controls.deadzone"
              />
            </label>
          </div>
        </details>
        <q-btn
          outline
          no-caps
          icon="mdi-cursor-move"
          class="full-width q-mb-sm"
          :label="$t('playPage.layoutEdit')"
          :disable="toolbarLocked"
          @click="beginEdit"
        />
        <div v-if="touchMode === 'pad'" class="column q-gutter-y-sm q-mb-sm">
          <q-toggle dense v-model="controls.touchFade" :label="$t('playPage.touchFade')" />
          <q-toggle v-if="!desktop && touchDevice" dense v-model="controls.touchLens" :label="$t('playPage.touchLens')" />
          <small v-if="!desktop && touchDevice && controls.touchLens">{{ $t('playPage.touchLensHint') }}</small>
        </div>
        <TouchCameraSettings v-if="touchMode === 'pad'" left v-model="controls.leftControl" v-model:speed="controls.movementSpeed" />
        <TouchCameraSettings v-if="touchMode === 'pad'" v-model="controls.rightControl" v-model:speed="controls.cameraSpeed" />
        <div class="row items-center justify-between q-mb-xs">
          <strong>{{ $t('playPage.lockSticks') }}</strong>
          <q-toggle v-if="['stick', 'floating'].includes(controls.leftControl)" v-model="controls.lockLeft" dense :label="$t('playPage.lockLeft')" />
          <q-toggle v-if="['stick', 'floating'].includes(controls.rightControl)" v-model="controls.lockRight" dense :label="$t('playPage.lockRight')" />
        </div>
        <label
          v-for="field in fields"
          v-show="field.key !== 'lockRadius' || (['stick', 'floating'].includes(controls.leftControl) && controls.lockLeft) || (['stick', 'floating'].includes(controls.rightControl) && controls.lockRight)"
          :key="field.key"
          >{{ $t('playPage.' + field.key) }} · {{ controls[field.key] }}
          <input
            type="range"
            :min="field.min"
            :max="field.max"
            :step="field.step || 1"
            v-model.number="controls[field.key]"
          />
        </label>
      </div>
      <div
        v-if="editing && !preview"
        class="camera-placeholder"
        data-move="facecam"
        :style="{
          ...gamePosition({ x: positions.facecam?.x, y: positions.facecam?.y }),
          '--camera-size': (positions.facecam?.size ?? 100) / 100,
        }"
        :aria-label="$t('twitch.preview')"
      >
        <q-icon name="mdi-video" size="24px" />
      </div>
      <GameVideo
        v-if="status !== 'error'"
        ref="gameVideo"
        :desktop="desktop"
        :embedded="embedded"
        :launch-resolution="launchResolution"
        :game-resolution="desktop ? desktopState.stats?.resolution?.join('x') : stats?.resolution"
        @preview-frame="sendDesktopLayout"
        @split="splitVideo = $event"
        @video-opacity="setVideoOpacity"
        :browser="!android && !desktop"
        :editing="editing"
        :dock="mediaDock"
        :avoid-toolbar="toolbarVisible || interrupted"
        :locked="toolbarLocked"
        @toggle-toolbar="toggleByTap"
        @show-toolbar="!toolbarLocked && (toolbarVisible = true)"
        :frame="positions.pip"
        @frame="updateFrame"
        @companion="publish"
        @game-volume="setGameVolume"
        :opacity="controls.touchOpacity / 100"
        :scale="controls.touchScale / 100"
      />
      <q-btn
        v-if="android && toolbarLocked && !toolbarVisible && !interrupted && !editing"
        class="unlock-toolbar"
        round
        flat
        icon="mdi-lock"
        :aria-label="$t('playPage.unlockToolbar')"
        @click="toggleToolbarLock"
      />
      <!-- Toolbar -->
      <div
        data-move="toolbar"
        :style="gamePosition(positions.toolbar)"
        class="stream-toolbar"
        role="group"
        :aria-label="$t('playPage.gameToolbar')"
        :class="{ visible: toolbarVisible || interrupted, mobile: touchDevice }"
        :inert="!toolbarVisible && !interrupted"
      >
        <div class="toolbar-row" :class="{ 'game-control-bar': touchDevice }">
          <template v-if="gameTitle && shown('gameIdentity')">
            <div class="game-title" :title="gameTitle">
              <GameLauncherIcon v-if="launcher" :launcher="launcher" class="launcher-logo" />
              <img
                v-else-if="gamePoster"
                :key="gamePoster"
                class="game-poster"
                :src="gamePoster"
                alt=""
                @error="$event.target.hidden = true"
              />
              <div class="ellipsis">{{ gameTitle }}</div>
            </div>
            <span class="tool-divider" aria-hidden="true" />
          </template>
          <q-btn
            v-if="desktop && !embedded && !waitingForSurface"
            class="resume-game"
            flat
            round
            icon="mdi-controller"
            :aria-label="$t('playPage.nativeGame.resume')"
            @click="resumeDesktop"
          >
            <q-tooltip>{{ $t('playPage.nativeGame.resume') }}</q-tooltip>
          </q-btn>
          <q-btn v-if="partyHere && !editing" flat dense no-caps
            icon="mdi-account-multiple" :size="touchDevice ? '15px' : 'sm'"
            :aria-label="roleDescription"
            @click="openGameDialog('party')">
            <q-badge v-if="partyController" color="primary" floating>P{{ partyController }}</q-badge>
            <q-badge v-else color="grey-8" floating><q-icon name="mdi-eye" /></q-badge>
            <q-tooltip>{{ roleDescription }}</q-tooltip>
          </q-btn>
          <PartyControllerButton v-if="!editing && spectating" :compact="touchDevice" />
          <TwitchButton
            ref="twitchButton"
            v-if="!editing && !guest"
            :key="sessionId"
            v-model:open="twitchOpen"
            :frame="positions.facecam"
            :locked="toolbarLocked"
            @frame="updateFrame($event, 'facecam')"
            :session-id="sessionId"
            :touch="touchDevice"
            :dock="twitchDock"
            :toolbar-visible="toolbarVisible || interrupted"
            :screen="streamContainerRef"
            :user-id="auth.user?.guid"
          />
          <q-btn
            flat
            dense
            :size="touchDevice ? '15px' : 'sm'"
            icon="mdi-multimedia"
            :aria-label="$t('playPage.gameVideo')"
            @click="toggleGameVideo"
          />
          <q-btn
            v-if="deviceState"
            flat dense size="15px"
            :icon="listening ? 'mdi-devices' : 'mdi-volume-off'"
            :aria-label="$t('playPage.gameDevices')"
            @click="openGameDialog('devices')"
          >
            <q-badge v-if="devices.length > 1" floating color="primary">{{ devices.length }}</q-badge>
            <q-tooltip>{{ $t('playPage.gameDevices') }}</q-tooltip>
          </q-btn>
          <q-btn
            v-if="gameVideo"
            flat
            dense
            size="15px"
            class="volume-handle"
            :icon="gameVideo.volumeIcon"
            :aria-label="$t('playPage.audioMixer')"
            :aria-expanded="gameVideo.mixer"
            @click="toggleMixer"
          />
          <q-btn
            v-if="!immersive"
            flat
            dense
            :size="touchDevice ? '15px' : 'sm'"
            icon="mdi-fullscreen"
            :aria-label="$t('playPage.gameFullscreen')"
            tabindex="-1"
            @click="onFullscreen"
          >
            <span v-if="!touchDevice" class="gt-md q-ml-xs">{{
              $t('playPage.gameFullscreen')
            }}</span>
            <q-tooltip class="lt-lg">{{ $t('playPage.gameFullscreen') }}</q-tooltip>
          </q-btn>
          <q-btn
            flat
            dense
            :size="touchDevice ? '15px' : 'sm'"
            v-if="!guest"
            icon="mdi-fit-to-screen-outline"
            :aria-label="$t('playPage.gameMatchResolution')"
            tabindex="-1"
            @click="onMatchResolution"
          >
            <span v-if="!touchDevice" class="gt-md q-ml-xs">{{
              $t('playPage.gameMatchResolution')
            }}</span>
            <q-tooltip class="lt-lg">{{ $t('playPage.gameMatchResolution') }}</q-tooltip>
          </q-btn>
          <q-btn
            flat
            dense
            :size="touchDevice ? '15px' : 'sm'"
            v-if="!guest && (!touchDevice || embedded)"
            icon="mdi-mouse"
            tabindex="-1"
            :aria-label="$t('playPage.gamePointerLock')"
            :aria-keyshortcuts="desktop ? 'Control+Alt+Shift+M' : undefined"
            @click="toggleMouseCapture"
          >
            <span v-if="!touchDevice" class="gt-md q-ml-xs">{{
              $t('playPage.gamePointerLock')
            }}</span>
            <q-tooltip v-if="desktop">{{ $t('playPage.gameMouseShortcut') }}</q-tooltip>
            <q-tooltip v-else class="lt-lg">{{ $t('playPage.gamePointerLock') }}</q-tooltip>
          </q-btn>
          <q-btn
            v-if="!guest && desktop && controllerConnected"
            flat
            dense
            size="15px"
            icon="mdi-cursor-default-outline"
            :color="padMouseActive ? 'primary' : undefined"
            :aria-label="$t('playPage.inputpadMouse')"
            :aria-pressed="padMouseActive"
            @click="padMouseActive = !padMouseActive"
          >
            <q-tooltip>{{ $t('playPage.inputpadMouse') }}</q-tooltip>
          </q-btn>
          <q-btn
            v-if="!touchDevice"
            flat
            dense
            icon="mdi-tune"
            :aria-label="$t('playPage.gameOptions')"
            :aria-pressed="settingsOpen"
            @click="settingsOpen = !settingsOpen"
          />
          <span v-if="touchDevice" class="tool-divider" aria-hidden="true" />
          <q-btn
            v-if="touchDevice"
            flat
            dense
            :disable="controllerConnected && !android"
            :aria-label="$t(controllerConnected ? 'playPage.padBack' : 'playPage.gameTouch')"
            :aria-pressed="
              (!embedded || desktopTouch) &&
              touchMode === 'pad' &&
              !keyboard &&
              !controllerConnected
            "
            :icon="controllerConnected ? controllerIcon : 'mdi-gamepad-variant-outline'"
            @click="controllerConnected ? (toolbarVisible = false) : chooseMode('pad')"
          />
          <template v-if="touchDevice">
            <q-btn
              v-for="tool in touchTools"
              v-show="shown(tool.label) || tool.active"
              :key="tool.icon"
              flat
              dense
              :icon="tool.icon"
              :aria-label="$t('playPage.' + tool.label)"
              :aria-pressed="tool.active"
              @click="tool.run"
              ><q-tooltip>{{ $t('playPage.' + tool.label) }}</q-tooltip></q-btn
            >
            <span class="tool-divider" aria-hidden="true" />
            <q-btn
              v-if="android && controllerConnected && stats?.needsAccess"
              flat
              dense
              icon="mdi-bluetooth-connect"
              :aria-label="$t('playPage.controllerBattery')"
              @click="requestControllerBattery"
            />
          </template>
          <q-btn
            v-if="android || desktop"
            class="force-saving"
            flat
            dense
            :icon="forceSaving ? 'mdi-leaf-circle' : 'mdi-leaf'"
            :color="effective.saving ? 'green-4' : undefined"
            :aria-label="$t(forceSaving ? 'playPage.releaseSaving' : 'playPage.forceSaving')"
            :aria-pressed="forceSaving"
            @click="toggleSaving"
          >
            <q-tooltip>{{
              $t(forceSaving ? 'playPage.releaseSaving' : 'playPage.forceSaving')
            }}</q-tooltip>
          </q-btn>
          <button
            type="button"
            class="stream-status"
            :aria-label="$t('playPage.gameDebug')"
            :aria-pressed="showDebug"
            @click="showDebug = !showDebug"
          >
            <q-icon
              v-if="stats?.hot"
              name="mdi-thermometer-alert"
              color="orange-4"
              :aria-label="$t('playPage.tooHot')"
            />
            <q-icon
              v-else-if="!android && !desktop && effective.saving"
              name="mdi-leaf"
              color="green-4"
              :aria-label="$t('playPage.energySaver')"
            />
            <q-icon
              v-if="stats?.cellular"
              name="mdi-signal-cellular-3"
              :aria-label="$t('playPage.cellular')"
            />
            <q-icon v-if="touchDevice && !shown('fpsPing')" name="mdi-chart-line" size="18px" />
            <span
              v-if="
                (android ||
                  (desktop &&
                    (stats.phone != null || (controllerConnected && stats.battery != null)))) &&
                shown('gameBattery')
              "
              class="quality batteries"
            >
              <span
                v-if="android || stats.phone != null"
                :aria-label="
                  $t(
                    desktop
                      ? stats.charging
                        ? 'playPage.laptopPower'
                        : 'playPage.laptopBattery'
                      : stats?.charging
                        ? 'playPage.phoneCharging'
                        : 'playPage.phoneBattery',
                  )
                "
                :class="{ slow: stats?.phone <= 15 }"
              >
                <q-icon
                  :name="
                    desktop
                      ? stats.charging
                        ? 'mdi-power-plug'
                        : 'mdi-laptop'
                      : stats?.charging
                        ? 'mdi-cellphone-charging'
                        : 'mdi-cellphone'
                  "
                  :color="stats?.charging ? 'green-4' : undefined"
                />
                {{ stats?.phone == null ? '—' : stats.phone + '%' }}
              </span>
              <span
                v-if="batteryTime"
                class="battery-time"
                :aria-label="$t('playPage.batteryTime', { minutes: device.minutes })"
                >≈ {{ batteryTime }}</span
              >
              <span
                v-if="
                  controllerConnected && !stats?.needsAccess && (android || stats.battery != null)
                "
                :class="{ slow: stats?.battery <= 15 }"
                :aria-label="$t('playPage.controllerBattery')"
              >
                <q-icon :name="controllerIcon" />
                {{ stats?.battery == null ? '—' : stats.battery + '%' }}
              </span>
            </span>
            <span v-if="shown('gameClock')" class="quality session-clock">
              <time :aria-label="$t('playPage.localTime')"
                ><q-icon name="mdi-clock-outline" /> {{ localTime }}</time
              >
              <span
                v-if="sessionTime"
                class="session-time"
                role="timer"
                :aria-label="$t('playPage.sessionTime')"
              >
                <q-icon name="mdi-timer-outline" /> {{ sessionTime }}
              </span>
            </span>
            <span v-if="touchDevice && shown('fpsPing')" class="quality">
              <span class="fps">{{ Math.round(stats?.fps || 0) }} FPS</span>
              <span
                :class="{ slow: health === 'qualityPoor', fair: health === 'qualityFair' }"
                :title="$t('playPage.' + health)"
              >
                <q-icon name="mdi-signal" size="15px" /> {{ ping ?? '—' }} ms
              </span>
            </span>
            <span
              v-if="touchDevice && shown('gameBitrate')"
              class="quality bitrate"
              :title="$t('playPage.gameBitrate')"
            >
              <q-icon name="mdi-download-network-outline" size="18px" aria-hidden="true" />
              <strong>{{ interrupted ? '—' : (stats?.mbps ?? '—') }}</strong>
              <span>Mbit/s</span>
            </span>
            <span v-else-if="!touchDevice" class="stats-text text-caption text-grey-5 q-ml-sm">
              {{ stats.mbps }} Mbps | {{ stats.fps }} fps | {{ ping ?? '—' }} ms
            </span>
            <span
              v-if="
                twitchButton?.viewers != null ||
                (twitchButton?.relay && twitchButton.status === 'live')
              "
              class="quality twitch-viewers"
              :title="twitchButton.viewerLabel"
              :aria-label="twitchButton.viewerLabel"
            >
              <q-icon name="mdi-eye-outline" size="16px" aria-hidden="true" />
              <strong
                >{{ twitchButton.viewers ?? '–'
                }}{{ twitchButton.partial && twitchButton.viewers != null ? '+' : '' }}</strong
              >
            </span>
          </button>
          <q-space v-if="!touchDevice" />
          <q-btn
            v-if="android || desktop"
            flat
            dense
            class="toolbar-lock"
            :icon="toolbarLocked ? 'mdi-lock' : 'mdi-lock-open-variant-outline'"
            :aria-label="$t(toolbarLocked ? 'playPage.unlockToolbar' : 'playPage.lockToolbar')"
            :aria-pressed="toolbarLocked"
            @click="toggleToolbarLock"
          />
          <q-btn
            flat
            dense
            :size="touchDevice ? '15px' : 'sm'"
            icon="mdi-close"
            :aria-label="$t('playPage.gameDisconnect')"
            class="disconnect"
            :color="touchDevice ? undefined : 'negative'"
            tabindex="-1"
            @click="requestExit"
          >
            <span v-if="!touchDevice" class="gt-md q-ml-xs">{{
              $t('playPage.gameDisconnect')
            }}</span>
            <q-tooltip class="lt-lg">{{ $t('playPage.gameDisconnect') }}</q-tooltip>
          </q-btn>
        </div>
        <div ref="mediaDock" class="media-dock toolbar-dock game-control-bar" />
        <div ref="twitchDock" class="twitch-dock toolbar-dock game-control-bar" />
        <div
          v-if="toolbarVisible && warning && !interrupted && !editing && !gameDialog && !showDebug"
          class="stream-warning toolbar-dock game-control-bar"
          role="status"
          aria-live="polite"
        >
          <q-icon :name="warning.icon" size="17px" />
          <span>{{ $t('playPage.' + warning.key, { value: warning.value }) }}</span>
        </div>
        <div v-if="interrupted" class="connection-notice" role="status" aria-live="polite">
          <q-icon name="mdi-wifi-off" size="20px" />
          <span>{{ $t('playPage.gameConnectionLost') }}</span>
          <template v-if="status === 'reconnecting' || desktopReconnecting">
            <q-spinner-dots size="20px" />
            <span>{{ $t('playPage.gameReconnecting') }}</span>
          </template>
          <q-btn
            v-else
            flat
            dense
            no-caps
            :label="$t('playPage.retry')"
            @click="stream.retryConnection"
          />
        </div>
        <div v-if="padMenu && focusLabel" class="pad-caption game-control-bar">
          {{ focusLabel }}
        </div>
      </div>
      <!-- Debug overlay -->
      <div
        v-if="showDebug"
        data-move="debug"
        :style="gamePosition(positions.debug)"
        class="debug-overlay"
      >
        <div class="debug-title">
          {{ $t('playPage.gameDebugTitle') }} · {{ $t('playPage.' + health) }}
        </div>
        <div class="route-label">
          {{
            $t(
              'playPage.' +
                (stats.route === 'turn'
                  ? 'viaTurn'
                  : stats.route === 'direct'
                    ? 'directRtc'
                    : 'routeUnknown'),
            )
          }}
          · {{ $t('playPage.chartWindow') }}
        </div>
        <div class="stream-charts">
          <div v-for="line in charts" :key="line.metric" :style="{ color: line.color }">
            {{ line.label }} · {{ line.current }}
            <svg viewBox="0 0 116 25" preserveAspectRatio="none" aria-hidden="true">
              <path d="M0 24H116M0 12H116" stroke="#ffffff22" />
              <polyline
                :points="line.points"
                fill="none"
                stroke="currentColor"
                stroke-width="1.6"
              />
            </svg>
          </div>
        </div>
        <div v-if="stats.hot">{{ $t('playPage.tooHot') }}</div>
        <div v-if="effective.saving || stats.cellular">
          {{ effective.fps }} FPS · {{ effective.bitrate }} Mbit/s
        </div>
        <div v-if="stats.videoBytes != null">
          {{ $t('playPage.videoBytes') }} · {{ (stats.videoBytes / 1e6).toFixed(1) }} MB
        </div>
        <div>{{ $t('playPage.gameResolution') }}: {{ stats.resolution }}</div>
        <div>
          {{ $t('playPage.gameCodec') }}: {{ stats.codec }} {{ stats.decoder }}
          <span v-if="stats.hardwareAccelerated != null">
            · {{ stats.hardwareAccelerated ? 'HW' : 'SW' }}</span
          >
        </div>
        <div>
          FPS: {{ stats.fps }} / {{ stats.targetFps || effective.fps }}
          <span v-if="stats.averageFps != null"> · Ø {{ stats.averageFps }}</span>
        </div>
        <div v-if="(android || desktop) && stats.gapMs != null">
          {{ $t('playPage.gameFrameGap') }} · {{ stats.gapMs }} ms
        </div>
        <div v-if="(android || desktop) && stats.rendered != null">
          {{ $t('playPage.decodedFps') }} · {{ stats.decodedFps }} FPS ·
          {{ $t('playPage.renderSkipped') }} ≥ {{ stats.renderSkipped }}
          <span v-if="stats.frameP95 != null">
            · {{ $t('playPage.frameInterval') }} P95 {{ stats.frameP95.toFixed(1) }} ms</span
          >
        </div>
        <div>{{ $t('playPage.gameBitrate') }}: {{ stats.mbps }} Mbps</div>
        <div v-if="gpuPercent != null">{{ $t('playPage.streamGpuLoad') }} · {{ gpuPercent }}%</div>
        <div class="pipeline-times">
          <div v-for="stage in latencyStages" :key="stage.label">
            <span>{{ $t(stage.label) }}</span>
            <strong>{{ stage.value == null ? '—' : stage.value + ' ms' }}</strong>
          </div>
        </div>
        <div>{{ $t('playPage.gameJitter') }}: {{ stats.jitter }}ms</div>
        <div v-if="desktop && (stats.fastMotion || stats.dmaBuf)">
          {{
            [stats.fastMotion && 'Motion', stats.dmaBuf && 'DMA-BUF', stats.colorMode]
              .filter(Boolean)
              .join(' · ')
          }}
        </div>
        <div v-if="desktop && stats.encoderScale < 100">Encoder · {{ stats.encoderScale }} %</div>
        <div v-if="stats.gccMbps">GCC · {{ stats.gccMbps.toFixed(1) }} Mbit/s</div>
        <div v-if="stats.bufferMs != null">
          {{ $t('playPage.gameBuffer') }} · {{ stats.bufferMs }} ms
        </div>
        <div v-if="(android || (desktop && embedded)) && stats.renderMs != null">
          <q-btn
            dense
            flat
            no-caps
            size="sm"
            icon="mdi-timer-outline"
            :label="$t('playPage.inputTest')"
            @click.stop="desktop ? desktopDiagnostic('game_input_probe') : stream.armInputProbe()"
          />
          <span v-if="stats.inputProbe">{{
            Number(stats.inputProbe) > 0
              ? '≈ ' + stats.inputProbe + ' ms'
              : desktop && stats.inputProbe === 'ready'
                ? $t('playPage.desktopProbeReady')
                : $t('playPage.probe.' + stats.inputProbe)
          }}</span>
          <div v-if="stats.inputDispatchMs != null">
            {{ $t('playPage.inputDispatch') }} · {{ stats.inputDispatchMs }} ms
          </div>
        </div>
        <div v-if="stats.renderMs != null">
          {{ desktop ? $t('playPage.gameRender') : 'EGL' }} · {{ stats.renderMs.toFixed(1) }} ms
        </div>
        <q-btn
          v-if="desktop"
          dense
          flat
          no-caps
          icon="mdi-connection"
          :disable="stats.switching || interrupted"
          :loading="stats.switching"
          :label="$t('playPage.testHandoff')"
          @click.stop="desktopDiagnostic('game_handoff')"
        />
        <div v-if="desktop && stats.phone != null">
          {{ $t(stats.charging ? 'playPage.laptopPower' : 'playPage.laptopBattery') }} ·
          {{ stats.phone }} % <span v-if="batteryTime">· ≈ {{ batteryTime }}</span>
        </div>
        <div v-if="desktop && stats.gameGain != null">
          {{ $t('playPage.desktopGameAudio') }} · {{ Math.round(stats.gameGain * 100) }} %
        </div>
        <div v-if="desktop && stats.inputMs != null">
          {{ $t('playPage.gameLocalInput') }} · {{ stats.inputMs }} ms
        </div>
        <div v-if="stats.processMs != null">
          {{ $t('playPage.gameProcessing') }} · {{ stats.processMs }} ms
        </div>
        <div>
          {{ $t('playPage.gamePacketsLost') }}: {{ stats.packetsLost }} ·
          {{ (stats.loss || 0).toFixed(1) }}%
        </div>
        <div>{{ $t('playPage.gameFramesDecoded') }}: {{ stats.frames }}</div>
        <div>
          {{ $t('playPage.gameController') }}:
          {{
            controllerConnected
              ? controllerName || $t('playPage.gameControllerConnected')
              : $t('playPage.gameControllerNone')
          }}
        </div>
      </div>
    </div>

    <div v-if="gameDialog" class="exit-layer" @click.self="dismissDialog">
      <section v-if="gameDialog === 'party'" class="exit-card" role="dialog"
        aria-modal="true" aria-labelledby="party-title">
        <div class="row no-wrap items-center justify-between">
          <h2 id="party-title">{{ t('party.gameGroup') }}</h2>
          <q-btn flat round dense class="cancel-exit" icon="mdi-close" :aria-label="t('common.close')" @click="dismissDialog" />
        </div>
        <q-list dark>
          <PartyDetails in-game :controller="partyController" @left="guest ? detached() : dismissDialog()" />
        </q-list>
      </section>
      <section v-else-if="gameDialog === 'devices'" class="exit-card" role="dialog"
        aria-modal="true" aria-labelledby="devices-title">
        <h2 id="devices-title">{{ $t('playPage.gameDevices') }}</h2>
        <div v-for="client in devices" :key="client.id" class="row items-center q-gutter-sm q-mb-sm">
          <q-icon :name="deviceIcons[client.kind]" size="22px" />
          <span class="col">
            {{ deviceNames[client.kind] }}
            <small v-if="client.id === localPlayer.id">({{ $t('playPage.localDevice') }})</small>
          </span>
          <q-icon v-if="client.id === deviceState.owner" name="mdi-volume-high" size="20px" />
          <q-btn v-if="client.id !== localPlayer.id" flat no-caps color="red-3"
            :disable="deviceBusy || client.disconnect" :label="$t('playPage.gameDisconnect')"
            @click="deviceCommand('disconnect', client.id)" />
        </div>
        <p v-if="deviceError" role="alert">{{ $t('playPage.exitGameFailed') }}</p>
        <div class="row justify-end q-gutter-sm">
          <q-btn flat no-caps class="cancel-exit" :label="$t('playPage.cancel')" @click="dismissDialog" />
          <q-btn v-if="!listening" unelevated no-caps color="primary" :disable="deviceBusy"
            :label="$t('playPage.listenHere')" @click="deviceCommand('listen')" />
        </div>
      </section>
      <section
        v-else-if="gameDialog === 'twitch'"
        role="dialog"
        aria-modal="true"
        aria-labelledby="twitch-title"
        class="exit-card"
      >
        <h2 id="twitch-title">
          {{ $t(twitchButton?.relay ? 'twitch.relayPrompt' : 'twitch.prompt') }}
        </h2>
        <p>{{ $t(twitchButton?.relay ? 'twitch.relayInfo' : 'twitch.publicHint') }}</p>
        <div class="row justify-end q-gutter-sm">
          <q-btn
            flat
            no-caps
            class="cancel-exit"
            :label="$t('twitch.skip')"
            @click="dismissDialog"
          />
          <q-btn
            unelevated
            no-caps
            color="deep-purple-7"
            icon="mdi-broadcast"
            class="go-live"
            :label="$t(twitchButton?.relay ? 'twitch.relayStart' : 'twitch.broadcast')"
            @click="confirmBroadcast"
          />
        </div>
      </section>
      <section
        v-else-if="gameDialog === 'leaveTwitch'"
        role="dialog"
        aria-modal="true"
        aria-labelledby="leave-title"
        class="exit-card"
      >
        <h2 id="leave-title">
          {{
            $t('twitch.leavePrompt').replaceAll(
              'Twitch',
              twitchButton?.relay ? 'ContentCreatorr' : 'Twitch',
            )
          }}
        </h2>
        <p>
          {{
            $t(twitchButton?.relay ? 'twitch.relayLeave' : 'twitch.leaveHint', {
              game: idleLimits.gameMinutes,
              twitch: idleLimits.twitchMinutes,
            })
          }}
        </p>
        <p v-if="exitFailed" class="text-red-3" role="alert">
          {{
            $t('twitch.stopError').replaceAll(
              'Twitch',
              twitchButton?.relay ? 'ContentCreatorr' : 'Twitch',
            )
          }}
        </p>
        <div class="row justify-end q-gutter-sm">
          <q-btn
            flat
            no-caps
            class="cancel-exit"
            :label="$t('playPage.cancel')"
            :disable="!!exiting"
            @click="dismissDialog"
          />
          <q-btn
            flat
            no-caps
            class="stop-twitch"
            :label="
              $t('twitch.stopOnly').replaceAll(
                'Twitch',
                twitchButton?.relay ? 'ContentCreatorr' : 'Twitch',
              )
            "
            :disable="!!exiting"
            @click="confirmExit('keep', 'stop')"
          />
          <q-btn
            unelevated
            no-caps
            color="deep-purple-7"
            class="keep-twitch"
            :label="$t('twitch.keep')"
            :disable="!!exiting"
            @click="confirmExit('keep', 'keep')"
          />
        </div>
      </section>
      <section
        v-else
        role="dialog"
        aria-modal="true"
        aria-labelledby="exit-title"
        class="exit-card"
      >
        <h2 id="exit-title">{{ $t('playPage.exitGame') }}</h2>
        <p>{{ $t(guest ? 'party.leaveGameHint' : interrupted ? 'playPage.leaveOfflineHint' : 'playPage.exitGameHint') }}</p>
        <p v-if="exitFailed" class="text-red-3" role="alert">{{ $t('playPage.exitGameFailed') }}</p>
        <div class="row justify-end q-gutter-sm">
          <q-btn
            flat
            no-caps
            class="cancel-exit"
            :label="$t('playPage.cancel')"
            :disable="!!exiting"
            @click="dismissDialog"
          />
          <q-btn
            flat
            no-caps
            v-if="!guest"
            class="end-game text-red-3"
            :label="$t('playPage.endGame')"
            :loading="exiting === 'end'"
            :disable="!!exiting"
            @click="confirmExit('end')"
          />
          <q-btn
            unelevated
            no-caps
            color="primary"
            class="keep-game"
            :label="$t(guest ? 'party.leaveGame' : interrupted ? 'playPage.leaveOffline' : 'playPage.keepGame')"
            :loading="exiting === 'keep'"
            :disable="!!exiting"
            @click="confirmExit('keep')"
          />
        </div>
      </section>
    </div>

    <!-- Error -->
    <div v-if="status === 'error'" class="flex flex-center loading-container">
      <div class="text-center">
        <q-icon name="mdi-alert-circle" size="80px" color="negative" />
        <div class="text-h5 text-white q-mt-lg">{{ $t('playPage.error') }}</div>
        <div class="text-body1 text-grey-4 q-mt-sm q-mb-lg">
          {{ statusText === 'noVideoReceived' ? $t('playPage.noVideoReceived') : statusText }}
        </div>
        <div class="q-gutter-sm">
          <q-btn color="primary" :label="$t('playPage.retry')" @click="$emit('retry')" />
          <q-btn color="grey-7" :label="$t('playPage.goBack')" outline @click="onBack" />
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { useGameMenu } from 'src/composables/useGameMenu'
import { useGameOverlay } from 'src/composables/useGameOverlay'
import { useGameShortcuts } from 'src/composables/useGameShortcuts'
import { useGameDialogs } from 'src/composables/useGameDialogs'
import GameLauncherIcon from 'src/components/GameLauncherIcon.vue'
import { useGameNetwork } from 'src/composables/useGameNetwork'
import TouchCameraSettings from 'src/components/TouchCameraSettings.vue'
import { generateDeviceId } from 'src/utils/deviceIdentity'
import { shortcutMap } from 'src/utils/gameShortcuts'
import { useI18n } from 'vue-i18n'
import { desktopGameHud } from 'src/utils/desktopGameHud'
import { pingLabel } from 'src/utils/gameDiagnostics'
import { usePosterSource } from 'src/composables/usePosterSource'
import { invoke } from '@tauri-apps/api/core'
import TouchKeyboard from './TouchKeyboard.vue'
import TouchTrackpad from './TouchTrackpad.vue'
import { useGameLens } from 'src/composables/useGameLens'
import { isWheel } from 'src/utils/touchActions'
import GameProfilePicker from './GameProfilePicker.vue'
import TouchActionEditor from './TouchActionEditor.vue'
import TouchGamepad from './TouchGamepad.vue'
import { useWebSocket } from 'src/composables/useWebSocket'
import { Notify } from 'quasar'
import { computed, ref, onMounted, onBeforeUnmount, watch } from 'vue'
import { onBeforeRouteLeave } from 'vue-router'
import { isAndroidApp } from 'src/utils/desktopPlatform'
import {
  androidGameLens,
  androidGameCodecs,
  setAndroidGameMode,
  requestControllerBattery,
} from 'src/services/nativePlayerCapacitor'
import { useCoordinatorStreaming } from 'src/composables/useCoordinatorStreaming'
import { useGameSessionContext } from 'src/composables/useGameSessionContext'
import TwitchButton from './TwitchButton.vue'
import { formatTime, getMediaImageUrl } from 'src/composables/useMediaFormatters'
import { useAuthStore } from 'src/stores/auth'
import {
  localGameSession,
} from 'src/services/gameSessions'
import {
  attachGameSession,
  renewGameTicket,
} from 'src/services/coordinatorService'
import { logger } from 'src/utils/logger'

import {
  gameResolutions as resolutions,
  gameToolbarKeys,
  pacingModes,
  touchFields,
  gameHealth,
  hasTouchGameControls,
  twitchOptions,
  readPreferences,
  gameQualityKey,
  writePreferences,
} from 'src/utils/gamePreferences'

import { useGameQuality } from 'src/composables/useGameQuality'
import { useGameWarnings } from 'src/composables/useGameWarnings'
import { useGameLayout, gamePosition, useGameControlProfile } from 'src/composables/useGameLayout'
import GameVideo from './GameVideo.vue'
import PartyDetails from './PartyDetails.vue'
import PartyControllerButton from './PartyControllerButton.vue'
const props = defineProps({
  desktopState: Object,
  gameSize: Object,
  launchResolution: String,
  attached: Boolean,
  partyController: { type: Number, default: 0 },
  partyGuest: Boolean,
  localPads: { type: Number, default: 1 },
  partySession: { type: String, default: null },
  remoteLaunch: Boolean,
  takeover: Boolean,
  sessionId: { type: String, required: true },
  wsTicket: { type: String, default: '' },
  websocketUrl: { type: String, default: '' },
  iceServers: { type: Array, default: () => [] },
  gameId: { type: String, default: '' },
  gameMedia: Object,
  gameTitle: { type: String, default: '' },
})

const guest = computed(() => props.partyGuest)
const partyHere = computed(() => !!props.partySession && props.partySession === props.sessionId)
const spectating = computed(() => partyHere.value && !props.partyController)
const roleDescription = computed(() => spectating.value ? t('party.spectator') : t('party.controller', { n:props.partyController }))
const desktop = Boolean(props.desktopState)
// The native renderer is selected once. A missed stats sample must not
// tear down input or paint the control panel over a running game.
const embedded = ref(false)
// Until the shell reports the presentation mode, keep the regular loader.
// Only an explicitly separate SDL surface needs the fallback controls.
const waitingForSurface = computed(
  () => desktop && !embedded.value && props.desktopState.stats?.embedded !== false,
)
const nativePointer = computed(() => !!props.desktopState?.stats?.native_pointer)
if (desktop)
  watch(
    () => props.desktopState.stats?.embedded,
    (value) => {
      if (value) {
        embedded.value = true
      }
    },
    { immediate: true },
  )
const viewport = ref([window.innerWidth, window.innerHeight])
const windowFocused = ref(document.hasFocus())
const desktopTouch = ref(navigator.maxTouchPoints > 0)
function syncWindow(event) {
  windowFocused.value =
    event?.type !== 'blur' && (event?.type === 'focus' || document.hasFocus()) && !document.hidden
  viewport.value = [window.innerWidth, window.innerHeight]
}
const { t } = useI18n()
const launcher = computed(() => props.gameMedia?.extra_data?.launcher)
const gamePoster = usePosterSource(() =>
  launcher.value ? null : getMediaImageUrl(props.gameMedia, { preferBackdrop: false, fallback: null }),
)
const gameVideo = ref(null)
const touchPad = ref(null)
const mediaDock = ref(null)
const twitchButton = ref(null)
const twitchDock = ref(null)
const twitchOpen = ref(false)
watch(
  () => props.sessionId,
  () => {
    twitchOpen.value = false
  },
)
const android = isAndroidApp()
const immersive = ref(false)
const touchDevice = desktop || hasTouchGameControls()
const auth = useAuthStore()
const { controls, personal, selectProfile, flush, layouts } = useGameControlProfile(props.gameId, auth)
const qualityScope = gameQualityKey(auth.user?.guid, props.gameId)
const saved = readPreferences(qualityScope)
const shortcuts = shortcutMap(saved.shortcuts)
const warningsEnabled = ref(saved.warnings !== false)
function saveWarnings(warnings) {
  writePreferences({ ...readPreferences(), warnings })
}
const {
  linkInfo, network, sourceFps, sourceSize, quality, device, batteryTime, forceSaving, toggleSaving,
  effective, changeAdaptation, changePacing, setManualRate, queueQuality, syncNetwork,
  trackStreamQuality, flushQuality, individualQuality, changeQualityScope,
} = useGameQuality({ saved, qualityScope, android, desktop, props, player: () => stream })
const hiddenTools = ref(Array.isArray(saved.hiddenTools) ? saved.hiddenTools : [])
const shown = (key) => !touchDevice || !hiddenTools.value.includes(key)
function toggleTool(key) {
  hiddenTools.value = shown(key)
    ? [...hiddenTools.value, key]
    : hiddenTools.value.filter((k) => k !== key)
  writePreferences({ ...readPreferences(), hiddenTools: hiddenTools.value })
}
function resizeTo(size) {
  if (guest.value) return
  const [w, h] = size.split('x').map(Number)
  if (desktop)
    return invoke('game_resize', { width: w, height: h }).catch((error) =>
      logger.debug('Game resize', error),
    )
  stream.sendResize(w, h)
}

const keyboard = ref(false)
const settingsOpen = ref(false)
const { editing, positions, selected, size, editLayout, finishLayout, resetLayout, intercept,
  grid, guide, preview, togglePreview, canUndo, undo, action, endResize } = useGameLayout(controls)
const editorAction = ref(null)
function openAction(radial,id) {
  editorAction.value = {radial,id:id || 'action-'+generateDeviceId()}
}
function changeAction(value) {
  action(editorAction.value.id, value)
  editorAction.value = null
}
watch(editing, value=>{ if (!value) editorAction.value=null })
function updateFrame(frame, key = 'pip') {
  if (!editing.value && !toolbarLocked.value)
    controls.value.touchLayout = { ...controls.value.touchLayout, [key]: frame }
}
function toggleMixer() {
  if (!listening.value) return openGameDialog('devices')
  settingsOpen.value = false
  gameVideo.value.mixer = !gameVideo.value.mixer
}
function toggleGameVideo() {
  if (!listening.value) return openGameDialog('devices')
  gameVideo.value?.openPicker()
  if (!padMenu.value) toolbarVisible.value = false
}
function beginEdit() {
  touchPad.value?.reset()
  settingsOpen.value = false
  if (gameVideo.value?.visible) gameVideo.value.dismiss()
  editLayout()
}
const fields = [...touchFields, { key: 'mouseSpeed', min: 0.5, max: 3, step: 0.1 }]
const guestPad = ref(true)
const touchMode = computed(() => spectating.value ? 'off' : guest.value ? (guestPad.value ? 'pad' : 'off') : controls.value.touchMode)
function chooseMode(mode) {
  if (guest.value) {
    if (mode === 'pad') guestPad.value = !guestPad.value
    return
  }
  if (embedded.value && !desktopTouch.value) {
    desktopTouch.value = true
    controls.value.touchMode = mode
    keyboard.value = false
    return
  }
  controls.value.touchMode = !keyboard.value && controls.value.touchMode === mode ? 'off' : mode
  keyboard.value = settingsOpen.value = false
}
const lensArmed = ref(false)
const tools = computed(() => [
  ...(lensEnabled.value ? [{
    icon: 'mdi-magnify-plus-outline',
    label: 'touchLens',
    active: lensArmed.value,
    run: () => { lensArmed.value = !lensArmed.value },
  }] : []),
  {
    icon: 'mdi-mouse',
    label: 'gameTrackpad',
    active: controls.value.touchMode === 'mouse',
    run: () => chooseMode('mouse'),
  },
  {
    icon: 'mdi-keyboard',
    label: 'gameKeyboard',
    active: keyboard.value,
    run: () => {
      settingsOpen.value = false
      keyboard.value = !keyboard.value
    },
  },
  {
    icon: 'mdi-tune',
    label: 'gameOptions',
    active: settingsOpen.value,
    run: () => {
      settingsOpen.value = !settingsOpen.value
    },
  },
])
const touchTools = computed(() => spectating.value ? [] : guest.value
  ? tools.value.filter(tool => !['gameTrackpad', 'gameKeyboard'].includes(tool.label))
  : tools.value)
const showDebug = ref(false)

const emit = defineEmits([
  'summary',
  'back',
  'retry',
  'disconnected',
  'fullscreen',
  'match-resolution',
  'party-reconnected',
])

// Only the input transport changes. SDL already owns WebRTC and physical controllers.
const nativeInput = desktop
  ? (message, physical) =>
      invoke('game_input', physical ? { message, physical } : { message }).catch((error) =>
        logger.debug('Game input', error),
      )
  : null
const gameDialog = ref('')
const exiting = ref('')
const phoneRumble = computed(
  () =>
    android &&
    touchDevice &&
    touchMode.value === 'pad' &&
    !editing.value &&
    !keyboard.value &&
    !gameDialog.value,
)
const idleLimits = twitchOptions(auth.user?.guid)
const stream = useCoordinatorStreaming({
  idleLimits,
  controllerOnly: guest.value,
  controllers: props.localPads,
  phoneRumble,
  android,
  onDetached: () => detached(),
  inputBlocked: () => !!gameDialog.value || spectating.value,
  onInputReset: () => {
    lensArmed.value = false
    lens.reset()
    touchPad.value?.reset()
  },
  onPadMenu: (action) => onPadMenu(action),
  quality: effective,
  nativeQuality: desktop
    ? (params) =>
        invoke('game_quality', params).catch((error) => logger.debug('Game quality', error))
    : null,
  rumbleEnabled: readPreferences().rumble !== false,
  attached: props.attached,
  renewTicket: props.attached
    ? (sid) => attachGameSession(props.gameId, { session_id: sid, mode: 'join', resume: true })
    : renewGameTicket,
  nativeInput,
  nativeMouse: desktop
    ? () => ({
        ...saved,
        ...controls.value,
        nativePointer: nativePointer.value,
        captured: captureMouse.value,
        relativeCaptured: relativeCaptured.value,
        resolution: props.desktopState.stats?.resolution ?? [
          props.desktopState.width,
          props.desktopState.height,
        ],
      })
    : null,
})
const { status, statusText, streaming, controllerConnected, controllerName } = stream
watch(spectating, (watching) => {
  if (watching) {
    keyboard.value = false
    stream.suspendGamepad()
  } else if (partyHere.value) {
    stream.resumeGamepad()
  }
})
const localPlayer = { id: generateDeviceId(), kind: desktop ? 'desktop' : android ? 'android' : 'browser' }
const deviceNames = { desktop: 'Desktop', android: 'Android', browser: 'Browser' }
const deviceIcons = { desktop: 'mdi-monitor', android: 'mdi-cellphone', browser: 'mdi-web' }
let requestedGain = 1
function setGameVolume(gain) {
  requestedGain = gain
  if (!listening.value) gain = 0
  if (desktop)
    return invoke('game_volume', { gain }).catch((error) => logger.debug('Game volume', error))
  stream.setGameVolume?.(gain)
}
if (desktop)
  watch(
    () => props.desktopState.stats,
    (info) => stream.sampleNativeStats(info),
  )
const hadFrame = ref(false)
const desktopReconnecting = computed(
  () =>
    desktop &&
    hadFrame.value &&
    ['connecting', 'negotiating'].includes(props.desktopState.phase),
)
const interrupted = computed(
  () => desktopReconnecting.value || ['reconnecting', 'interrupted'].includes(status.value),
)
async function desktopDiagnostic(command) {
  try {
    await invoke(command)
  } catch (error) {
    logger.warn('Desktop game diagnostics', error)
  }
}
const stats = computed(() => {
  const state = props.desktopState
  if (interrupted.value) return { ...stream.stats?.value, fps: 0, rtt: 0, mbps: 0 }
  if (!state) return stream.stats?.value
  const info = state.stats ?? {}
  const [width, height] = info.resolution ?? [state.width, state.height]
  return {
    resolution: width + '×' + height,
    frames: info.frames ?? 0,
    fps: Math.round(info.render_fps ?? info.fps ?? 0),
    rendered: info.rendered,
    decodedFps: Math.round(info.fps ?? 0),
    renderSkipped: info.render_skipped,
    renderMs: info.render_ms,
    frameP95: info.frame_p95,
    gapMs: info.gap_ms,
    inputMs: info.input_ms,
    gameGain: info.game_gain,
    inputProbe:
      info.input_result ?? [null, 'still', 'ready', 'waiting', 'expired'][info.input_probe],
    switching: info.switching,
    phone: info.battery,
    charging: info.charging,
    chargeUah: info.battery_remaining,
    estimatedMinutes: info.battery_minutes,
    battery: info.controller_battery,
    powerSave: info.power_save,
    captureMs: info.capture_ms,
    encodeMs: info.encode_ms,
    decodeTime: info.decode_ms?.toFixed(1) ?? '—',
    packetsLost: info.packets_lost ?? '—',
    codec: info.video_codec === 'h265' ? 'HEVC' : info.video_codec?.toUpperCase() || saved.codec,
    gccMbps: info.gcc_kbps ? info.gcc_kbps / 1000 : undefined,
    targetFps: stream.stats?.value?.targetFps,
    encoderScale: stream.stats?.value?.encoderScale,
    fastMotion: info.fast_motion,
    dmaBuf: info.dma_buf,
    colorMode: info.color_mode,
    loss: stream.stats?.value?.loss,
    stalled: stream.stats?.value?.stalled,
    reduced: stream.stats?.value?.reduced,
    target: stream.stats?.value?.target,
    mbps: info.mbps?.toFixed(1) ?? '—',
    rtt: info.rtt_ms,
    jitter: info.jitter_ms?.toFixed(1) ?? '—',
  }
})
const ping = computed(() => pingLabel(stats.value?.rtt))
const latencyStages = computed(() => {
  const s = stats.value
  const ms = (n) => (Number.isFinite(n) ? n.toFixed(1) : null)
  return [
    { label: 'playPage.gameCapture', value: !interrupted.value ? ms(s?.captureMs) : null },
    { label: 'playPage.gameEncode', value: !interrupted.value ? ms(s?.encodeMs) : null },
    { label: 'playPage.gameNetworkRtt', value: ping.value },
    {
      label: 'playPage.gameDecode',
      value: !interrupted.value && s?.decodeTime > 0 ? s.decodeTime : null,
    },
  ]
})
const history = ref([])
let firstFrame,
  previousReport,
  bytes = 0,
  frames = 0,
  seconds = 0
watch(stats, (sample) => {
  if (!streaming.value || interrupted.value || !sample || (!desktop && document.hidden)) {
    previousReport = null
    return
  }
  const now = performance.now()
  if (firstFrame == null && (sample.frames || sample.fps)) firstFrame = now
  if (firstFrame == null) return
  const dt = previousReport == null ? 0 : (now - previousReport) / 1000
  previousReport = now
  if (dt > 0 && dt < 4) {
    seconds += dt
    frames += (Number(sample.fps) || 0) * dt
    if (desktop) bytes += (Number(sample.mbps) || 0) * dt * 125000
  }
  if (!desktop) bytes = sample.receivedBytes ?? sample.videoBytes ?? bytes
  if (history.value.length && now - history.value.at(-1).time < 800) return
  history.value = [
    ...history.value.filter((row) => now - row.time < 30000),
    {
      time: now,
      fps: sample.fps,
      rtt: sample.rtt,
      loss: sample.loss,
      mbps: sample.mbps,
    },
  ].slice(-30)
})
const charts = computed(() =>
  [
    ['fps', 'FPS', 60, '#6be3be'],
    ['rtt', 'ms', 80, '#8dcfff'],
    ['mbps', 'Mbit/s', 10, '#c1afff'],
    ['loss', '%', 2, '#ffc980'],
  ].map(([metric, unit, floor, color]) => {
    const rows = history.value
    const values = rows.map((row) => Number(row[metric]) || 0)
    const max = Math.max(floor, ...values)
    const points = values
      .map((value, i) =>
        [116 - ((rows.at(-1).time - rows[i].time) * 116) / 30000, 24 - (23 * value) / max].join(
          ',',
        ),
      )
      .join(' ')
    return {
      metric,
      color,
      points,
      label: metric === 'mbps' ? 'Bitrate' : metric.toUpperCase(),
      current: values.length
        ? values.at(-1).toFixed(metric === 'loss' || metric === 'mbps' ? 1 : 0) + ' ' + unit
        : '—',
    }
  }),
)
function summarize() {
  if (firstFrame == null || !seconds) return
  emit('summary', {
    duration: formatTime(Math.floor((performance.now() - firstFrame) / 1000)),
    fps: Math.round(stats.value?.averageFps ?? frames / seconds),
    bytes: Math.round(bytes),
  })
}
const controllerIcon = computed(() => {
  const name = controllerName?.value || ''
  if (/xbox|xinput/i.test(name)) return 'mdi-microsoft-xbox'
  if (/dualshock|dualsense|playstation/i.test(name)) return 'mdi-sony-playstation'
  if (/nintendo|joy-con/i.test(name)) return 'mdi-nintendo-switch'
  return 'mdi-gamepad-variant'
})
trackStreamQuality(stats, interrupted)
watch(
  () => desktop ? props.desktopState.phase : status.value,
  (phase) => {
    if (phase !== 'streaming') return
    // A guest may have been assigned a different slot while disconnected.
    if (partyHere.value) emit('party-reconnected')
    hadFrame.value = true
    if (desktop) stream.applyQuality()
  },
  { immediate: true },
)
const health = computed(() => gameHealth(stats.value))
const { warning, gpuPercent } = useGameWarnings({
  sessionId: () => props.sessionId,
  stats, streaming, interrupted, showDebug, warningsEnabled, controllerConnected, effective, desktop,
})
let disposed = false
const {
  deviceState, devices, listening, deviceBusy, deviceError, deviceCommand,
  sessionTime, localTime, sessionClock, flushContext,
} = useGameSessionContext({
  localPlayer, stats, gameVideo, exiting,
  sessionId: () => props.sessionId,
  active: () => !guest.value && streaming.value && (!desktop || props.desktopState.phase === 'streaming'),
  account: () => auth.user?.guid,
  attached: () => props.attached,
  onOwnershipChange() {
    setGameVolume(requestedGain)
    touchPad.value?.reset()
    stream.resetControls?.()
  },
  onDisconnect: () => confirmExit('keep', 'keep', true),
})
let unlisten
const splitVideo = ref(false)
let desktopOpacity = 1
let desktopFrame
function setVideoOpacity(value) {
  desktopOpacity = value
  sendDesktopLayout(desktopFrame)
}
function sendDesktopLayout(frame) {
  desktopFrame = frame
  const { x = 0.98, y = 0.06, size = 100 } = frame ?? {}
  invoke('game_overlay', { layout: { x, y, size, opacity: desktopOpacity, split: splitVideo.value } }).catch((error) =>
    logger.debug('Game layout', error),
  )
}
if (desktop) {
  watch(splitVideo, () => sendDesktopLayout(desktopFrame))
  watch(() => positions.value.pip, sendDesktopLayout, { immediate: true })
}

const videoRef = ref(null)
const streamContainerRef = ref(null)
const {
  toolbarVisible, toolbarLocked, captureMouse, focusGame, toggleMouseCapture,
  toggleToolbarLock, toggleByTap, resumeDesktop, controllerMenu,
} = useGameOverlay({
  desktop, android, touchDevice, embedded, windowFocused, interrupted, gameDialog, editing,
  gameVideo, settingsOpen, keyboard, nativePointer, videoRef, stream, controls, sessionClock,
  twitchOpen, controllerOnly: guest.value,
})
const relativeCaptured = computed(
  () => nativePointer.value && controls.value.relative && captureMouse.value,
)
const padMouseActive = ref(false)
watch([() => props.sessionId, controllerConnected], () => {
  padMouseActive.value = false
})

if (desktop) {
  watch(
    () => props.desktopState.stats?.controller_connected,
    (value) => {
      if (typeof value === 'boolean') controllerConnected.value = value
    },
    { immediate: true },
  )
  const hud = computed(() => ({
    viewport: viewport.value,
    focused: windowFocused.value,
    listening: listening.value,
    captureMouse: captureMouse.value,
    inputProfile: {
      relative: controls.value.relative,
      mouseSpeed: controls.value.mouseSpeed,
      deadzone: controls.value.deadzone,
      swapFace: controls.value.swapFace,
      padMouse: padMouseActive.value,
    },
    ...desktopGameHud({
      title: props.gameTitle,
      clock: localTime.value,
      elapsed: sessionTime.value,
      stats: stats.value,
      shown,
      broadcast: twitchButton.value,
      media: gameVideo.value?.nowPlaying,
      quality: quality.value,
      locked: toolbarLocked.value,
      reconnecting: desktopReconnecting.value,
      prompt: !!gameDialog.value,
      warning: desktopReconnecting.value
        ? t('playPage.gameReconnecting')
        : warning.value && t('playPage.' + warning.value.key, { value: warning.value.value }),
      buttons: ['menu', 'media', 'audio', 'broadcast', 'leave'].map((key) =>
        t('playPage.nativeGame.buttons.' + key),
      ),
      hint: t('playPage.nativeGame.hud'),
    }),
  }))
  watch(
    () => JSON.stringify(hud.value),
    () => {
      invoke('game_hud', { hud: hud.value }).catch((error) => logger.debug('Game HUD', error))
    },
    { immediate: true, flush: 'post' },
  )
}
const wrapper = ref(null)
const { padMenu, focusLabel, navigateControls, onPadMenu } = useGameMenu({
  desktop, android, controllerConnected, gameDialog, toolbarVisible, gameVideo, settingsOpen,
  stream, editing, twitchOpen, keyboard, wrapper, controllerMenu, dismissDialog: () =>
  dismissDialog(),
})
const {
  stopRequested, detached, requestExit, openGameDialog, dismissDialog, confirmBroadcast,
  confirmExit, onBack, exitFailed,
} = useGameDialogs({
  props, desktop, auth, twitchButton, gameVideo, streaming, interrupted, gameDialog, exiting,
  controllerMenu, stream, idleLimits, padMenu, wrapper, deviceError, navigateControls, flushContext,
  status, emit,
})
watch(partyHere, (here, wasHere) => {
  if (!here && wasHere) {
    if (guest.value) detached()
    else if (gameDialog.value === 'party') dismissDialog()
  }
})
const { onFullscreen } = useGameShortcuts({
  desktop, shortcuts, embedded, gameDialog, editing, gameVideo, toggleMouseCapture, requestExit,
  stream, toolbarVisible, toggleGameVideo, toggleMixer, twitchOpen, showDebug, dismissDialog,
  controllerMenu, onPadMenu, resumeDesktop, emit,
})
// Only a tap that starts on the uncovered game surface belongs to the toolbar.
// Prevent the synthetic mouse click that would also capture the pointer in the game.
let tap = null
const lens = useGameLens(videoRef, android ? androidGameLens : null, (pointerId) => {
  if (tap?.id === pointerId) tap = null
})
const lensEnabled = computed(() => touchDevice && !desktop && controls.value.touchLens &&
  touchMode.value === 'pad' && streaming.value && !editing.value && !keyboard.value &&
  !settingsOpen.value && !interrupted.value && !gameDialog.value)
watch(lensEnabled, (enabled) => {
  if (!enabled) lens.reset()
})
watch([lensEnabled, toolbarVisible], () => { lensArmed.value = false })
function handleSurface(event) {
  if (editing.value) {
    tap = null
    if (preview.value && touchPad.value && event.pointerType === 'touch') {
      const free = event.target === videoRef.value || event.target === event.currentTarget
      if (touchPad.value.stickGesture(event, free)) return
    }
    return intercept(event)
  }
  if (!touchDevice || ((!desktop || embedded.value) && event.pointerType === 'mouse')) return
  const surface = event.target === videoRef.value || event.target === event.currentTarget
  if (lensArmed.value && event.type === 'pointerdown' && lens.handle(event, surface, true)) {
    event.preventDefault()
    lensArmed.value = false
    return
  }
  // An active stick owns its pointer until release, even when held still.
  if (touchPad.value?.stickGesture?.(event, surface)) return
  if (lensEnabled.value && lens.handle(event, surface)) return
  if (event.type === 'pointerdown') {
    if (!surface || event.button !== 0 || !event.isPrimary) return
    event.preventDefault()
    tap = { id: event.pointerId, x: event.clientX, y: event.clientY, time: event.timeStamp }
    return
  }
  if (!tap || event.pointerId !== tap.id) return
  const moved = Math.hypot(event.clientX - tap.x, event.clientY - tap.y) > 10
  if (event.type === 'pointermove' && !moved) return
  if (event.type === 'pointerup' && surface && !moved && event.timeStamp - tap.time < 350) {
    toggleByTap()
  }
  tap = null
}

// Quasar forwards Android Back to the router. Close transient controls
// first, then use the same confirmation as the toolbar disconnect button.
onBeforeRouteLeave(() => {
  if (stopRequested.value) return
  if (gameDialog.value) {
    dismissDialog()
    return false
  }
  if (gameVideo.value?.optionsOpen || gameVideo.value?.moving) {
    gameVideo.value.optionsOpen = gameVideo.value.moving = false
    return false
  }
  if (gameVideo.value?.mixer && !stopRequested.value) {
    gameVideo.value.mixer = false
    return false
  }
  if (editing.value && !stopRequested.value) {
    if (editorAction.value) editorAction.value=null
    else if (preview.value) togglePreview()
    else finishLayout(false)
    return false
  }
  if (gameVideo.value?.visible && !stopRequested.value) {
    gameVideo.value.dismiss()
    return false
  }
  if ((keyboard.value || settingsOpen.value) && streaming.value && !stopRequested.value) {
    keyboard.value = settingsOpen.value = false
    return false
  }
  if (props.sessionId && status.value !== 'error') {
    requestExit()
    return false
  }
})

const stopAdminMessages = useWebSocket().on('game_admin_message', (data) => {
  if (data.session_id === props.sessionId && typeof data.text === 'string') {
    Notify.create({ message: data.text, html: false, position: 'top', timeout: 8000, icon: 'mdi-message-text' })
  }
})
onBeforeUnmount(stopAdminMessages)

const stopGameControls = useWebSocket().on('remote_control', async (data) => {
  const { command, payload } = data
  if (!auth.user?.guid || data.from_user_id !== auth.user.guid ||
      !props.sessionId || props.sessionId !== payload?.session_id ||
      props.gameId !== payload.media_guid) return
  if (command === 'park_game') await confirmExit('keep', 'keep', true)
  if (command === 'game_media') await gameVideo.value?.remoteCommand(payload)
})
onBeforeUnmount(stopGameControls)

// A native session ID may arrive after mount. Keep the notification filter in
// sync across all players, including browser reconnects and late IDs.
watch(
  () => (status.value === 'error' ? '' : props.sessionId),
  (id, _, cleanup) => {
    if (!id) return
    localGameSession.value = id
    cleanup(() => {
      if (localGameSession.value === id) localGameSession.value = ''
    })
  },
  { immediate: true, flush: 'sync' },
)
const { prepareNetwork } = useGameNetwork({
  linkInfo, device, syncNetwork, stream,
})
onMounted(async () => {
  if (desktop) {
    for (const name of ['focus', 'blur', 'resize']) window.addEventListener(name, syncWindow)
    document.addEventListener('visibilitychange', syncWindow)
    syncWindow()
    const { listen } = await import('@tauri-apps/api/event')
    unlisten = await listen('game:picture', ({ payload }) => {
      if (typeof payload === 'object')
        return updateFrame({ x: payload.x, y: payload.y, size: payload.size })
      if (['picker', 'controls', 'mixer', 'broadcast'].includes(payload)) {
        if (editing.value) finishLayout(false)
        settingsOpen.value = keyboard.value = false
        toolbarVisible.value = true
      }
      if (payload === 'broadcast') {
        twitchOpen.value = true
        return
      }
      if (payload === 'mixer' && gameVideo.value) {
        gameVideo.value.mixer = true
        return
      }
      if (payload === 'controls') return
      gameVideo.value?.action(payload)
    })
    const removePicture = unlisten
    const removePad = await listen('game:pad-menu', ({ payload }) => {
      if (disposed) return
      if (payload === 'exit') {
        requestExit()
      } else if (payload === 'disconnected') {
        controllerMenu.value = false
        toolbarVisible.value = false
      } else if (payload === 'guide') {
        if (editing.value) finishLayout(false)
        onPadMenu('guide')
      } else if (controllerMenu.value && document.hasFocus()) stream.navigateMenu(payload)
    })
    unlisten = () => {
      removePicture()
      removePad()
    }
    if (disposed) unlisten()
    return
  }
  let codecs
  // Listen before enabling Android game mode, which reports already connected pads.
  stream.bindInput(videoRef.value, streamContainerRef.value)
  if (android) {
    immersive.value = await setAndroidGameMode(true, props.localPads)
    if (disposed || stopRequested.value) return
    const [available] = await Promise.all([
      androidGameCodecs(sourceSize.value, sourceFps),
      prepareNetwork(),
    ])
    if (disposed || stopRequested.value) return
    codecs = available
  }
  stream.connectWebSocket(
    props.sessionId,
    props.wsTicket,
    props.iceServers,
    props.websocketUrl,
    codecs,
  )
})

watch(
  [embedded, videoRef],
  ([active, surface], _, cleanup) => {
    if (!active || !surface) return
    if (nativePointer.value && !gameDialog.value && !gameVideo.value?.visible)
      toolbarVisible.value = false
    document.body.classList.add('streamarr-native-video')
    stream.bindInput(surface, streamContainerRef.value)
    if (!gameDialog.value && !gameVideo.value?.visible) surface.focus({ preventScroll: true })
    cleanup(() => {
      document.body.classList.remove('streamarr-native-video')
      if (document.pointerLockElement === surface) document.exitPointerLock?.()
      stream.unbindInput()
    })
  },
  { flush: 'post', immediate: true },
)
onBeforeUnmount(() => {
  for (const name of ['focus', 'blur', 'resize']) window.removeEventListener(name, syncWindow)
  document.removeEventListener('visibilitychange', syncWindow)
  flushQuality()
  summarize()
  disposed = true
  flush()
  unlisten?.()
  if (android) setAndroidGameMode(false)
  stream.stopStream()
})

watch(status, (next) => {
  if (next === 'error') {
    stream.stopStream(true)
    if (android) setAndroidGameMode(false)
  }
})


// Deliberate resolution re-match: streams normally keep their launch
// resolution and the video scales client-side (instant). This asks the
// server to re-encode at the current window size for a crisp native frame,
// which briefly rebuilds the pipeline — hence it's user-initiated only.
function onMatchResolution() {
  if (guest.value) return
  if (desktop) return emit('match-resolution')
  stream.applyResolution(props.launchResolution)
  document.activeElement?.blur()
}

</script>

<style lang="scss" scoped>
.exit-layer {
  position: absolute;
  inset: 0;
  display: grid;
  place-items: center;
  background: #02071199;
  z-index: 60;
}
.exit-card {
  width: min(480px, 94vw);
  max-height: 92dvh;
  overflow: auto;
  padding: 20px;
  color: white;
  background: var(--game-panel, #101a29);
  border: 1px solid #ffffff26;
  border-radius: 20px;
  box-shadow: 0 12px 40px #0006;
  h2 {
    margin: 0 0 8px;
    font-size: 20px;
    font-weight: 600;
    line-height: 1.3;
  }
  p {
    color: #c8d4e5;
  }
}
.game-stream-wrapper {
  width: 100%;
  height: 100%;
  background: #000;
}

.game-stream-wrapper.handheld {
  position: fixed;
  inset: 0;
  z-index: 2100;
  .stream-container {
    height: 100%;
  }
}
.unlock-toolbar {
  position: absolute;
  z-index: 10;
  top: max(6px, env(safe-area-inset-top));
  left: 50%;
  transform: translateX(-50%);
  width: 44px;
  height: 44px;
  font-size: 13px;
  background: var(--game-glass);
  color: #e1efff;
  opacity: 0.72;
}
.connection-notice {
  margin: 4px auto 0;
  white-space: normal;
  pointer-events: auto;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  width: max-content;
  max-width: 90%;
  padding: 10px 16px;
  color: white;
  background: var(--game-panel);
  border: 1px solid #ffffff30;
  border-radius: 16px;
  font-size: 14px;
  .q-icon {
    color: #ffd184;
  }
  .q-btn {
    color: #8cd8ff;
  }
}
.loading-container {
  width: 100%;
  height: 100vh;
  background: rgba(0, 0, 0, 0.95);
}

.stream-container {
  position: relative;
  container-type: size;
  --game-glass: #0c182bc4;
  --game-panel: #0c182bea;
  width: 100%;
  height: calc(100dvh - 50px); // subtract q-header height
  background: #000;
  display: flex;
  align-items: center;
  justify-content: center;
  overflow: hidden;

  &:fullscreen,
  &:-webkit-full-screen {
    width: 100vw;
    height: 100vh;
  }
}

.stream-container :deep(.game-lens) {
  position: absolute;
  pointer-events: none;
  z-index: 4;
  border: 1px solid #ffffff99;
  border-radius: 14px;
  box-shadow: 0 4px 20px #0009;
}

.stream-video {
  width: 100%;
  height: 100%;
  object-fit: contain;
  cursor: none;
}

.stream-container.side-by-side .stream-video:not(.relative-capture) {
  width: 50%;
  margin-right: auto;
}
// Wayland locks the cursor where it was released. Even over PiP or the
// right-hand video, its button events belong to the game during capture.
.stream-video.desktop-input.relative-capture {
  z-index: 3;
}
.stream-video.desktop-input {
  position: absolute;
  inset: 0;
  pointer-events: auto;
  user-select: none;
  outline: none;
}
.stream-charts {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 4px 10px;
  margin: 6px 0;
  svg {
    display: block;
    width: 100%;
    height: 24px;
  }
}
.debug-overlay {
  max-width: min(94vw, 430px);
  max-height: calc(100dvh - 60px);
  overflow: auto;
  position: absolute;
  top: 48px;
  right: 12px;
  background: var(--game-panel);
  color: #ddf5ff;
  font-family: 'Courier New', monospace;
  font-size: 12px;
  padding: 10px 14px;
  border-radius: 6px;
  border: 1px solid rgba(0, 255, 0, 0.3);
  z-index: 20;
  pointer-events: auto;
  line-height: 1.4;

  .pipeline-times {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 5px 16px;
    margin: 8px 0;
    padding: 7px 0;
    border-block: 1px solid #ffffff24;
    div {
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      gap: 4px;
    }
    strong {
      color: #8dcfff;
      font-variant-numeric: tabular-nums;
      white-space: nowrap;
    }
  }

  .debug-title {
    font-weight: bold;
    color: #0ff;
    margin-bottom: 4px;
    font-size: 13px;
  }
}

.launcher-logo {
  font-size: 24px;
  flex: none;
}
.game-poster {
  width: 25px;
  height: 36px;
  flex: none;
  border-radius: 4px;
  object-fit: cover;
}
.game-title {
  display: flex;
  align-items: center;
  gap: 8px;
  max-width: min(28vw, 260px);
  min-width: 64px;
  margin-inline: 10px 4px;
  font-size: 13px;
  font-weight: 600;
  line-height: 1.3;
}
.stream-status {
  display: flex;
  align-items: center;
  flex: none;
  min-height: 44px;
  padding: 0 3px;
  border: 0;
  border-radius: 12px;
  color: inherit;
  background: transparent;
  cursor: pointer;
  &:active,
  &[aria-pressed='true'] {
    background: #ffffff20;
  }
}
.quality.session-clock {
  flex: none;
  align-items: flex-start;
  color: white;
  font-weight: 600;
  time,
  .session-time {
    display: flex;
    align-items: center;
    gap: 4px;
  }
  .session-time {
    font-weight: 500;
    color: #c4d9ef;
  }
}
.tool-divider {
  flex: 0 0 1px;
  height: 22px;
  margin-inline: 5px;
  background: #ffffff45;
}
.quality {
  display: flex;
  flex-direction: column;
  line-height: 1.1;
  .fps {
    color: white;
    font-weight: 600;
  }
  align-items: center;
  gap: 4px;
  margin-inline: 5px;
  font-variant-numeric: tabular-nums;
  color: #8ce5b5;
  font-size: 12px;
}
.quality.bitrate {
  display: grid;
  grid-template-columns: auto auto;
  color: white;
  strong {
    font-weight: 600;
  }
  .q-icon {
    grid-row: 1 / 3;
  }
}
.batteries {
  display: grid;
  justify-items: start;
  .battery-time {
    color: #c4d9ef;
  }
  .battery-time:not(:last-child) {
    grid-column: 2;
    grid-row: 1;
  }
  align-items: flex-start;
  color: #e4edf9;
  .q-icon {
    font-size: 14px;
  }
}
.slow {
  color: #ffb56a;
}
.profile-picker {
  margin-bottom: 12px;
  span {
    color: #b6c7d9;
  }
}
.gcd-select {
  background: #172539;
  color: white;
  padding: 8px;
  border: 0;
  border-radius: 10px;
}
.profile-switch {
  display: grid;
  grid-template-columns: 1fr 1fr;
  background: #ffffff12;
  padding: 3px;
  border-radius: 20px;
  .q-btn {
    border-radius: 18px;
    padding: 4px;
  }
  [aria-pressed='true'] {
    background: #1468bf;
  }
}
.quality .fair {
  color: #ffd184;
}
.bar-options {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 12px 6px;
  font-size: 13px;
}
.quick-quality {
  details {
    margin: 8px 0;
    border-top: 1px solid #ffffff26;
  }
  summary {
    cursor: pointer;
    padding: 10px 0;
    font-weight: 600;
  }
  margin-bottom: 10px;
  padding-bottom: 8px;
  border-bottom: 1px solid #fff3;
  .q-btn {
    font-size: 11px;
  }
}
.pad-options {
  position: absolute;
  z-index: 11;
  top: calc(max(6px, env(safe-area-inset-top)) + 56px);
  left: 50%;
  transform: translateX(-50%);
  background: var(--game-panel);
  color: white;
  border-radius: 12px;
  padding: 12px;
  width: min(360px, 92vw);
  max-height: 70dvh;
  overflow: auto;
  input {
    display: block;
    width: 100%;
    margin: 8px 0;
  }
}
.handheld .stream-video {
  touch-action: none;
}
// Keep a tap target above the trackpad without taking its left-click gesture.
.stream-container:not(.editing) :deep(.trackpad .surface) {
  top: calc(max(6px, env(safe-area-inset-top)) + 50px);
}
.stream-toolbar.mobile {
  top: max(6px, env(safe-area-inset-top));
  max-width: calc(100% - 104px);
  .q-btn {
    flex: 0 0 42px;
    height: 42px;
    border-radius: 50%;
  }
  [aria-pressed='true'] {
    background: var(--game-active);
  }
  .disconnect {
    color: #ffaba8;
  }
}
.stream-toolbar {
  position: absolute;
  top: 0;
  left: 50%;
  transform: translateX(-50%);
  &:not(.mobile) .toolbar-row {
    background: var(--game-panel);
    border: 1px solid rgba(255, 255, 255, 0.1);
    border-top: none;
    border-radius: 0 0 8px 8px;
    padding: 4px 16px;
    gap: 8px;
  }
  width: max-content;
  max-width: 100%;
  opacity: 0;
  pointer-events: none;
  transition: opacity 0.2s;
  z-index: 10;
  white-space: nowrap;

  &.visible {
    opacity: 1;
    .toolbar-row,
    .twitch-dock,
    .media-dock {
      pointer-events: auto;
    }
  }
}

.toolbar-row {
  display: flex;
  align-items: center;
  overflow-x: auto;
  scrollbar-width: none;
}
.game-stream-wrapper :deep([data-tv-focus]) {
  box-shadow:
    inset 0 0 0 3px #a0deff,
    0 0 10px #328ad688;
  transition:
    background-color 100ms,
    box-shadow 100ms;
  outline: 2px solid #93d4ff !important;
  outline-offset: -2px;
  background: #337bbd88 !important;
}
.pad-caption {
  margin: 4px auto;
  width: fit-content;
  padding: 3px 10px;
  font-size: 12px;
}
.twitch-dock:empty,
.media-dock:empty {
  display: none;
}
.toolbar-dock {
  display: flex;
  align-items: center;
  width: fit-content;
  max-width: calc(100% - 48px);
  padding-inline: 8px;
  margin: 0 auto;
  position: relative;
  border-top: 0;
  border-radius: 0 0 20px 20px;
}
.stream-warning {
  justify-content: center;
  gap: 6px;
  padding: 5px 12px;
  white-space: normal;
  overflow-wrap: anywhere;
  color: #ffe2ae;
  font-size: 13px;
  font-weight: 500;
  pointer-events: none;
}
@container (max-width: 680px) {
  .twitch-dock,
  .media-dock {
    max-width: 100%;
    overflow-x: auto;
    scrollbar-width: none;
  }
}
.stream-toolbar:not(.mobile) .toolbar-dock {
  background: var(--game-panel);
  border-color: #ffffff1a;
}
.stream-toolbar.mobile .toolbar-dock {
  &::before,
  &::after {
    content: '';
    position: absolute;
    top: 0;
    width: 12px;
    height: 12px;
    pointer-events: none;
    background: radial-gradient(
      circle at bottom left,
      transparent 11px,
      #ffffff50 11.5px,
      var(--game-glass) 12px
    );
  }
  &::before {
    right: 100%;
  }
  &::after {
    left: 100%;
    transform: scaleX(-1);
  }
}
.stats-text {
  font-size: 11px;
}
.camera-placeholder {
  position: absolute;
  right: max(14px, env(safe-area-inset-right));
  top: max(12px, env(safe-area-inset-top));
  width: calc(min(20%, 32vh, 240px) * var(--camera-size, 1));
  aspect-ratio: 16/9;
  display: grid;
  place-items: center;
  border-radius: 9px;
  background: #161924b3;
  color: white;
  z-index: 2;
}
.layout-grid::before {
  background-image: linear-gradient(#a7dcff35 1px, transparent 1px),linear-gradient(90deg,#a7dcff35 1px, transparent 1px) !important;
  background-size:24px 24px !important;
  background-position:calc(50% + 12px) calc(50% + 12px) !important;
}
.layout-guides {
  position:absolute;inset:0;pointer-events:none;z-index:35;
  background:linear-gradient(#72e4ff,#72e4ff) var(--guide-x) 0/1px 100% no-repeat,
    linear-gradient(#72e4ff,#72e4ff) 0 var(--guide-y)/100% 1px no-repeat;
}
.layout-tools {
  position: absolute;
  flex-wrap:wrap;
  justify-content:center;
  width:max-content;
  z-index: 40;
  top: max(18%, env(safe-area-inset-top));
  left: 50%;
  transform: translateX(-50%);
  display: flex;
  align-items: center;
  padding: 4px;
  max-width: 98%;
  background: var(--game-panel);
  border: 1px solid #82ceff88;
  border-radius: 16px;
  color: white;
  .q-btn {
    min-width: min(11vw, 42px);
    min-height: 40px;
  }
  .layout-size,
  .layout-hint {
    width: min(210px, 85vw);
    display: flex;
    align-items: center;
    justify-content: center;
    gap: 6px;
    border-left: 1px solid #ffffff38;
    padding: 4px 12px;
    font-size: 13px;
    min-height: 36px;
    text-align: center;
    input {
      flex: 1;
      min-width: 0;
      accent-color: #70dcff;
      height: 32px;
    }
    output {
      min-width: 42px;
      font-variant-numeric: tabular-nums;
    }
  }
}
.editing {
  touch-action: none;
  user-select: none;
  &::before {
    content: '';
    position: absolute;
    inset: 0;
    z-index: 1;
    background: #040d1d77;
  }
  :deep([data-move]) {
    outline: 1px dashed #7ccaff;
    cursor: move;
    touch-action: none;
    pointer-events: auto;
  }
  :deep([data-selected]) {
    outline: 2px solid #70dcff;
    outline-offset: 2px;
    border-radius: 12px;
  }
  :deep([data-move] *) {
    pointer-events: none;
  }
}
</style>
