if not Engine.IsZombiesMode() then return end

local root = Engine.GetLuiRoot()
if not root then return end

local step = 0
local timer = LUI.UITimer.new(100, { name = "demo_tracks", dispatchChildren = false }, nil, false, false, false, false)
timer.timerEventTarget = timer
timer:registerEventHandler("demo_tracks", function()
    if Engine.InFrontend() or not mods or not mods.setviewmodeltime
        or not mods.setviewmodelrate or not mods.clearviewmodelanim then return end

    if step == 50 then
        mods.clearviewmodelanim(0, "demo_dial")
        mods.clearviewmodelanim(0, "demo_rotor")
        step = 0
        return
    end

    local position = math.min(step, 20, 50 - step) / 20
    local rate = step < 20 and 1 or (step < 30 and 0 or -1)
    if mods.setviewmodeltime(0, "demo_dial", position) then
        mods.setviewmodelrate(0, "demo_rotor", rate)
        step = step + 1
    else
        step = 0
    end
end)
root:addElement(timer)
