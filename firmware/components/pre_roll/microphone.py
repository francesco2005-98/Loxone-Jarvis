import esphome.codegen as cg
from esphome.components import audio, microphone
import esphome.config_validation as cv
from esphome.const import CONF_ID, CONF_MICROPHONE

DEPENDENCIES = ["esp32"]

CONF_HISTORY = "history"

pre_roll_ns = cg.esphome_ns.namespace("pre_roll")
PreRollMicrophone = pre_roll_ns.class_("PreRollMicrophone", microphone.Microphone, cg.Component)


def _same_format(config):
    audio.set_stream_limits(
        min_bits_per_sample=16, max_bits_per_sample=16, min_channels=1, max_channels=1, min_sample_rate=16000, max_sample_rate=16000
    )(config)
    return config


CONFIG_SCHEMA = cv.All(
    microphone.MICROPHONE_SCHEMA.extend(
        {
            cv.GenerateID(): cv.declare_id(PreRollMicrophone),
            cv.Required(CONF_MICROPHONE): cv.use_id(microphone.Microphone),
            # The voice assistant buffers 512 ms until the server answers. The history has to leave room in there.
            cv.Optional(CONF_HISTORY, default="200ms"): cv.All(
                cv.positive_time_period_milliseconds,
                cv.Range(max=cv.TimePeriod(milliseconds=300)),
            ),
        }
    ).extend(cv.COMPONENT_SCHEMA),
    _same_format,
)


async def to_code(config):
    var = cg.new_Pvariable(config[CONF_ID])
    await cg.register_component(var, config)
    await microphone.register_microphone(var, config)
    cg.add(var.set_microphone(await cg.get_variable(config[CONF_MICROPHONE])))
    cg.add(var.set_history_ms(config[CONF_HISTORY]))
