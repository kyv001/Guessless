from random import randrange


def choice_weighted[T](options: list[T], weights: list[int]) -> T:
    target = randrange(sum(weights))
    acc = 0
    for option, weight in zip(options, weights):
        acc += weight
        if acc > target:
            return option
    return options[-1] # 来让类型检查器满意
